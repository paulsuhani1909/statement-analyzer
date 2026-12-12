"""Tests that call the real HTTP API the way the web page does (FastAPI TestClient)."""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, main  # noqa: E402
from app.store import Store  # noqa: E402
from tests.pdfutil import encrypt_pdf, line_statement  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "sample_statement.csv"
CSV = SAMPLE.read_bytes()


def _csv(content: bytes = CSV, name: str = "s.csv"):
    return {"file": (name, content, "text/csv")}


@pytest.fixture
def client(monkeypatch):
    """The app with login off and a fresh in-memory database."""
    monkeypatch.delenv("REQUIRE_LOGIN", raising=False)
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    monkeypatch.setenv("JWT_SECRET", "t" * 40)
    monkeypatch.setattr(main, "_store", Store(":memory:"))
    monkeypatch.setattr(main, "_limiter", auth.LoginLimiter())
    return TestClient(main.app)


@pytest.fixture
def secure(client, monkeypatch):
    """Same app, but with REQUIRE_LOGIN=1."""
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    return client


def _register(c, name="suhani", password="longpassword1"):
    r = c.post("/auth/register", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


# ---- basics -----------------------------------------------------------------------------------

def test_health_and_home_page(client):
    assert client.get("/health").json() == {"status": "ok"}
    page = client.get("/")
    assert page.status_code == 200 and "Statement Analyzer" in page.text


def test_sample_has_everything_the_page_needs(client):
    data = client.get("/sample", params={"seed": 1}).json()
    assert {"report", "transactions", "roast", "excluded"} <= set(data)
    assert data["report"]["summary"]["transactions"] == len(data["transactions"]) == 347


def test_sample_roast_can_be_switched_off(client):
    assert "roast" not in client.get("/sample", params={"roast": "false"}).json()


def test_excluded_payees_disappear(client):
    data = client.get("/sample", params={"exclude": ["Swiggy", "Zomato"]}).json()
    assert data["excluded"] == ["Swiggy", "Zomato"]
    assert not {"Swiggy", "Zomato"} & {t["merchant"] for t in data["transactions"]}


# ---- /analyze ---------------------------------------------------------------------------------

def test_analyze_a_csv(client):
    r = client.post("/analyze", files=_csv())
    assert r.status_code == 200
    assert r.json()["report"]["summary"]["total_spent"] > 0


def test_analyze_stores_nothing(client):
    client.post("/analyze", files=_csv())
    assert client.get("/uploads").json() == {"uploads": []}


def test_unsupported_file_type_is_a_clear_422(client):
    r = client.post("/analyze", files=_csv(b"hello", "notes.txt"))
    assert r.status_code == 422 and "Unsupported" in r.json()["detail"]


def test_a_csv_that_is_not_a_statement_is_a_422(client):
    r = client.post("/analyze", files=_csv(b"a,b\n1,2\n"))
    assert r.status_code == 422


def test_oversized_upload_is_rejected(client):
    r = client.post("/analyze", files=_csv(b"a" * (main.MAX_UPLOAD_BYTES + 1)))
    assert r.status_code == 413


def test_pdf_statement(client):
    r = client.post("/analyze", files={"file": ("s.pdf", line_statement(), "application/pdf")})
    assert r.status_code == 200 and r.json()["report"]["summary"]["transactions"] == 5


def test_protected_pdf_needs_its_password(client):
    pytest.importorskip("pypdf")
    locked = {"file": ("s.pdf", encrypt_pdf(line_statement(), "pw1234"), "application/pdf")}
    r = client.post("/analyze", files=locked)
    assert r.status_code == 422 and "password" in r.json()["detail"].lower()
    ok = client.post("/analyze", files=locked, data={"password": "pw1234"})
    assert ok.status_code == 200


# ---- saved history ----------------------------------------------------------------------------

def test_history_is_empty_until_something_is_saved(client):
    assert client.get("/history").status_code == 404
    assert client.get("/uploads").json() == {"uploads": []}


def test_save_then_read_history(client):
    saved = client.post("/statements", files=_csv()).json()
    assert saved["rows_added"] == 347 and saved["rows_skipped"] == 0
    history = client.get("/history").json()
    assert len(history["transactions"]) == 347 and all("id" in t for t in history["transactions"])
    assert len(client.get("/uploads").json()["uploads"]) == 1


def test_saving_the_same_file_twice_adds_nothing(client):
    client.post("/statements", files=_csv())
    again = client.post("/statements", files=_csv()).json()
    assert again["rows_added"] == 0 and again["rows_skipped"] == 347
    assert len(client.get("/uploads").json()["uploads"]) == 1


def test_remove_one_statement(client):
    client.post("/statements", files=_csv())
    upload_id = client.get("/uploads").json()["uploads"][0]["id"]
    assert client.delete(f"/uploads/{upload_id}").json() == {"removed_transactions": 347}
    assert client.get("/history").status_code == 404
    assert client.delete(f"/uploads/{upload_id}").status_code == 404


def test_delete_everything(client):
    client.post("/statements", files=_csv())
    assert client.delete("/history").json() == {"deleted": True}
    assert client.get("/history").status_code == 404


def test_history_respects_exclusions(client):
    client.post("/statements", files=_csv())
    data = client.get("/history", params={"exclude": "Swiggy"}).json()
    assert "Swiggy" not in {t["merchant"] for t in data["transactions"]}


def test_changing_a_category_applies_to_the_whole_payee(client):
    client.post("/statements", files=_csv())
    txns = client.get("/history").json()["transactions"]
    swiggy = [t for t in txns if t["merchant"] == "Swiggy" and t["amount"] < 0]
    r = client.patch(f"/transactions/{swiggy[0]['id']}/category", json={"category": "Shopping"})
    assert r.status_code == 200 and r.json()["updated"] == len(swiggy) > 1
    after = client.get("/history").json()["transactions"]
    assert {t["category"] for t in after if t["merchant"] == "Swiggy" and t["amount"] < 0} == {"Shopping"}


def test_changing_one_row_only(client):
    client.post("/statements", files=_csv())
    txns = client.get("/history").json()["transactions"]
    swiggy = [t for t in txns if t["merchant"] == "Swiggy" and t["amount"] < 0]
    r = client.patch(f"/transactions/{swiggy[0]['id']}/category",
                     json={"category": "Shopping", "apply_to_payee": False})
    assert r.json()["updated"] == 1


def test_category_errors(client):
    assert client.patch("/transactions/999999/category", json={"category": "Food"}).status_code == 404
    assert client.patch("/transactions/1/category", json={"category": ""}).status_code == 422


def test_category_choices_include_the_built_in_ones(client):
    cats = client.get("/categories").json()["categories"]
    assert "Food Delivery" in cats and "Other Shops (UPI)" in cats


# ---- login mode -------------------------------------------------------------------------------

def test_login_config_reports_the_mode(client, monkeypatch):
    assert client.get("/auth/config").json()["login_required"] is False
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    assert client.get("/auth/config").json()["login_required"] is True


def test_auth_routes_are_off_when_login_is_off(client):
    r = client.post("/auth/login", json={"username": "a", "password": "bbbbbbbb"})
    assert r.status_code == 404


def test_register_login_and_me(secure):
    headers = _register(secure)
    assert secure.get("/auth/me", headers=headers).json() == {"username": "suhani"}
    ok = secure.post("/auth/login", json={"username": "SUHANI", "password": "longpassword1"})
    assert ok.status_code == 200 and ok.json()["token"]


def test_registration_rules(secure):
    _register(secure)
    dup = secure.post("/auth/register", json={"username": "Suhani", "password": "longpassword1"})
    assert dup.status_code == 409
    weak = secure.post("/auth/register", json={"username": "newbie", "password": "short"})
    assert weak.status_code == 422


def test_registration_can_be_closed(secure, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "0")
    r = secure.post("/auth/register", json={"username": "newbie", "password": "longpassword1"})
    assert r.status_code == 403


def test_wrong_password_and_unknown_user_look_the_same(secure):
    _register(secure)
    wrong = secure.post("/auth/login", json={"username": "suhani", "password": "nope-nope-1"})
    ghost = secure.post("/auth/login", json={"username": "ghost", "password": "nope-nope-1"})
    assert wrong.status_code == ghost.status_code == 401
    assert wrong.json() == ghost.json()


def test_repeated_wrong_passwords_lock_the_account_for_a_while(secure):
    _register(secure)
    for _ in range(5):
        secure.post("/auth/login", json={"username": "suhani", "password": "nope-nope-1"})
    r = secure.post("/auth/login", json={"username": "suhani", "password": "longpassword1"})
    assert r.status_code == 429


@pytest.mark.parametrize("method,path", [
    ("get", "/history"), ("get", "/uploads"), ("get", "/categories"), ("get", "/auth/me"),
    ("delete", "/history"), ("delete", "/uploads/1"),
])
def test_data_routes_need_a_token(secure, method, path):
    r = getattr(secure, method)(path)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_uploading_needs_a_token_too(secure):
    assert secure.post("/analyze", files=_csv()).status_code == 401
    assert secure.post("/statements", files=_csv()).status_code == 401


def test_a_bad_token_is_refused(secure):
    r = secure.get("/history", headers={"Authorization": "Bearer not-a-real-token"})
    assert r.status_code == 401


def test_public_pages_stay_public(secure):
    assert secure.get("/").status_code == 200
    assert secure.get("/health").status_code == 200
    assert secure.get("/sample").status_code == 200


def test_logged_in_user_can_do_everything(secure):
    headers = _register(secure)
    assert secure.post("/analyze", files=_csv(), headers=headers).status_code == 200
    assert secure.post("/statements", files=_csv(), headers=headers).status_code == 200
    assert secure.get("/history", headers=headers).status_code == 200


def test_users_cannot_see_or_touch_each_others_history(secure):
    alice, bob = _register(secure, "alice"), _register(secure, "bobby", "longpassword2")
    secure.post("/statements", files=_csv(), headers=alice)
    upload_id = secure.get("/uploads", headers=alice).json()["uploads"][0]["id"]
    txn_id = secure.get("/history", headers=alice).json()["transactions"][0]["id"]

    assert secure.get("/history", headers=bob).status_code == 404
    assert secure.get("/uploads", headers=bob).json() == {"uploads": []}
    assert secure.delete(f"/uploads/{upload_id}", headers=bob).status_code == 404
    assert secure.patch(f"/transactions/{txn_id}/category", json={"category": "Cash"}, headers=bob).status_code == 404
    secure.delete("/history", headers=bob)  # bob wiping "everything" must not touch alice

    assert len(secure.get("/history", headers=alice).json()["transactions"]) == 347


def test_a_token_signed_with_another_secret_is_refused(secure, monkeypatch):
    headers = _register(secure)
    monkeypatch.setenv("JWT_SECRET", "z" * 40)
    assert secure.get("/history", headers=headers).status_code == 401
