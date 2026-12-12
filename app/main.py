"""FastAPI app.  Run with:  uvicorn app.main:app --reload"""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import auth
from .service import analyze_bytes, category_choices, history_result, save_statement
from .store import LOCAL_USER, Store

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB is plenty for a statement
INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
SAMPLE_PATH = Path(__file__).resolve().parent.parent / "sample_data" / "sample_statement.csv"

app = FastAPI(
    title="Statement Analyzer",
    version="0.2.0",
    description="Upload bank/UPI statements (CSV, Excel or PDF) and get categorized spending, "
                "recurring charges, a next-month forecast and an optional roast. Statements can be saved "
                "to a local database so months build up into one history.",
)

_store: Store | None = None


def get_store() -> Store:
    """One Store per process, created on first use (tests replace the module variable)."""
    global _store
    if _store is None:
        _store = Store()
    return _store


_limiter = auth.LoginLimiter()


def current_user_id(authorization: str | None = Header(None)) -> int:
    """Who is calling. With login off everyone is the one local user; with REQUIRE_LOGIN=1 a valid token is needed."""
    if not auth.login_required():
        return LOCAL_USER
    try:
        user_id = auth.user_from_header(authorization, auth.get_secret())
    except auth.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}) from None
    if get_store().get_user(user_id) is None:
        raise HTTPException(status_code=401, detail="Not logged in.", headers={"WWW-Authenticate": "Bearer"})
    return user_id


def current_store(user_id: int = Depends(current_user_id)) -> Store:
    """The saved history of whoever is calling, and nobody else's."""
    return get_store().for_user(user_id)


class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class CategoryChange(BaseModel):
    category: str = Field(min_length=1, max_length=40)
    apply_to_payee: bool = True


async def _read_upload(file: UploadFile) -> bytes:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 5 MB).")
    return content


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(INDEX_PATH)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/auth/config")
def auth_config() -> dict:
    """Tells the page whether to show a login screen."""
    return {"login_required": auth.login_required(), "registration_open": auth.registration_open()}


def _session(user_id: int, username: str) -> dict:
    return {"token": auth.create_token(user_id, username, auth.get_secret()), "username": username}


@app.post("/auth/register")
def register(credentials: Credentials) -> dict:
    if not auth.login_required():
        raise HTTPException(status_code=404, detail="Login is turned off on this server.")
    if not auth.registration_open():
        raise HTTPException(status_code=403, detail="New accounts are closed on this server.")
    username = credentials.username.strip()
    try:
        auth.validate_credentials(username, credentials.password)
        user_id = get_store().create_user(username, auth.hash_password(credentials.password))
    except ValueError as exc:
        taken = "taken" in str(exc)
        raise HTTPException(status_code=409 if taken else 422, detail=str(exc)) from exc
    return _session(user_id, username)


@app.post("/auth/login")
def login(credentials: Credentials) -> dict:
    if not auth.login_required():
        raise HTTPException(status_code=404, detail="Login is turned off on this server.")
    username = credentials.username.strip()
    try:
        _limiter.check(username)
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    user = get_store().find_user(username)
    # Always run one scrypt check, so an unknown username takes as long as a wrong password.
    ok = auth.verify_password(credentials.password, user["password_hash"] if user else auth.DUMMY_HASH)
    if not (user and ok):
        _limiter.fail(username)
        raise HTTPException(status_code=401, detail="Wrong username or password.")
    _limiter.reset(username)
    return _session(user["id"], user["username"])


@app.get("/auth/me")
def me(user_id: int = Depends(current_user_id)) -> dict:
    user = get_store().get_user(user_id)
    return {"username": user["username"] if user else "local"}


@app.get("/sample")
def sample(
    roast: bool = Query(True, description="Include roast mode commentary"),
    seed: int | None = Query(None, description="Seed for reproducible roast wording"),
    exclude: list[str] = Query(default=[], description="Payee names to leave out of every number"),
) -> dict:
    """Analyze the bundled synthetic statement, so the UI can be tried without a real file."""
    if not SAMPLE_PATH.exists():
        raise HTTPException(status_code=404, detail="Sample statement missing. Run: python scripts/make_sample.py")
    try:
        return analyze_bytes(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), roast=roast, seed=seed, exclude=exclude)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/analyze")
async def analyze(
    file: UploadFile = File(...),
    password: str | None = Form(None, description="Password for a protected PDF (never stored)"),
    roast: bool = Query(True, description="Include roast mode commentary"),
    seed: int | None = Query(None, description="Seed for reproducible roast wording"),
    include_transactions: bool = Query(True, description="Include the categorized transaction list"),
    exclude: list[str] = Query(default=[], description="Payee names to leave out of every number"),
    _user: int = Depends(current_user_id),
) -> dict:
    """Analyze one statement. Nothing is stored."""
    content = await _read_upload(file)
    try:
        return analyze_bytes(
            file.filename or "", content, roast=roast, seed=seed, include_transactions=include_transactions,
            exclude=exclude, password=password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/statements")
async def save(
    file: UploadFile = File(...),
    password: str | None = Form(None, description="Password for a protected PDF (never stored)"),
    store: Store = Depends(current_store),
) -> dict:
    """Save a statement to the history. Transactions that are already saved are skipped."""
    content = await _read_upload(file)
    try:
        return save_statement(store, file.filename or "", content, password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/history")
def history(
    roast: bool = Query(True, description="Include roast mode commentary"),
    seed: int | None = Query(None, description="Seed for reproducible roast wording"),
    exclude: list[str] = Query(default=[], description="Payee names to leave out of every number"),
    store: Store = Depends(current_store),
) -> dict:
    """Analysis across everything saved so far."""
    try:
        return history_result(store, roast=roast, seed=seed, exclude=exclude)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/history")
def delete_history(store: Store = Depends(current_store)) -> dict:
    """Delete every saved statement, transaction and category correction."""
    store.clear_all()
    return {"deleted": True}


@app.get("/uploads")
def uploads(store: Store = Depends(current_store)) -> dict:
    return {"uploads": store.list_uploads()}


@app.delete("/uploads/{upload_id}")
def delete_upload(upload_id: int, store: Store = Depends(current_store)) -> dict:
    try:
        return {"removed_transactions": store.delete_upload(upload_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/categories")
def categories(store: Store = Depends(current_store)) -> dict:
    return {"categories": category_choices(store)}


@app.patch("/transactions/{txn_id}/category")
def change_category(txn_id: int, change: CategoryChange, store: Store = Depends(current_store)) -> dict:
    """Correct a category. By default it applies to every payment to the same payee, now and in future uploads."""
    try:
        return store.set_category(txn_id, change.category, change.apply_to_payee)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
