import pytest

jwt = pytest.importorskip("jwt")

from app import auth

SECRET = "x" * 40


def test_password_roundtrip_and_wrong_password():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("scrypt$") and "correct horse" not in stored
    assert auth.verify_password("correct horse", stored)
    assert not auth.verify_password("wrong horse", stored)


def test_same_password_hashes_differently():
    assert auth.hash_password("samepassword") != auth.hash_password("samepassword")


def test_garbage_hash_is_rejected_not_crashed():
    assert not auth.verify_password("x", "not a hash")
    assert not auth.verify_password("x", "scrypt$a$b$c$d$e")


@pytest.mark.parametrize("user,pw", [("ab", "longenough1"), ("has space", "longenough1"), ("fine_name", "short")])
def test_validation_rejects_bad_credentials(user, pw):
    with pytest.raises(ValueError):
        auth.validate_credentials(user, pw)


def test_validation_accepts_good_credentials():
    auth.validate_credentials("suhani.p-1", "a decent passphrase")


def test_token_roundtrip():
    token = auth.create_token(7, "suhani", SECRET)
    assert auth.decode_token(token, SECRET) == 7


def test_expired_token():
    token = auth.create_token(7, "suhani", SECRET, hours=1, now=1_000_000)
    with pytest.raises(auth.AuthError, match="expired"):
        auth.decode_token(token, SECRET)


def test_wrong_secret_and_tampering_are_rejected():
    token = auth.create_token(7, "suhani", SECRET)
    with pytest.raises(auth.AuthError):
        auth.decode_token(token, "y" * 40)
    with pytest.raises(auth.AuthError):
        auth.decode_token(token[:-2] + "ab", SECRET)


def test_token_without_signature_algorithm_is_rejected():
    import base64, json
    b64 = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    forged = f'{b64({"alg": "none", "typ": "JWT"})}.{b64({"sub": "1", "exp": 9999999999})}.'
    with pytest.raises(auth.AuthError):
        auth.decode_token(forged, SECRET)


def test_header_parsing():
    token = auth.create_token(3, "a", SECRET)
    assert auth.user_from_header(f"Bearer {token}", SECRET) == 3
    assert auth.user_from_header(f"bearer {token}", SECRET) == 3
    for bad in (None, "", "Bearer", f"Basic {token}", "Bearer nonsense"):
        with pytest.raises(auth.AuthError):
            auth.user_from_header(bad, SECRET)


def test_login_limiter_blocks_then_recovers():
    now = [0.0]
    lim = auth.LoginLimiter(limit=3, window=60, clock=lambda: now[0])
    for _ in range(3):
        lim.check("Sam")
        lim.fail("sam")
    with pytest.raises(auth.AuthError) as err:
        lim.check("SAM")
    assert err.value.status == 429
    now[0] = 61
    lim.check("sam")


def test_login_limiter_reset_on_success():
    lim = auth.LoginLimiter(limit=1)
    lim.fail("a")
    lim.reset("a")
    lim.check("a")


def test_secret_from_env_and_file(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "from-env")
    assert auth.get_secret() == "from-env"
    monkeypatch.delenv("JWT_SECRET")
    f = tmp_path / ".jwt_secret"
    first = auth.get_secret(f)
    assert len(first) == 64 and auth.get_secret(f) == first


def test_login_flags(monkeypatch):
    monkeypatch.delenv("REQUIRE_LOGIN", raising=False)
    assert auth.login_required() is False
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    assert auth.login_required() is True
