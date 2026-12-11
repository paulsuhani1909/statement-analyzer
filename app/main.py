"""FastAPI app.  Run with:  uvicorn app.main:app --reload"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .service import analyze_bytes, category_choices, history_result, save_statement
from .store import Store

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
) -> dict:
    """Save a statement to the history. Transactions that are already saved are skipped."""
    content = await _read_upload(file)
    try:
        return save_statement(get_store(), file.filename or "", content, password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/history")
def history(
    roast: bool = Query(True, description="Include roast mode commentary"),
    seed: int | None = Query(None, description="Seed for reproducible roast wording"),
    exclude: list[str] = Query(default=[], description="Payee names to leave out of every number"),
) -> dict:
    """Analysis across everything saved so far."""
    try:
        return history_result(get_store(), roast=roast, seed=seed, exclude=exclude)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/history")
def delete_history() -> dict:
    """Delete every saved statement, transaction and category correction."""
    get_store().clear_all()
    return {"deleted": True}


@app.get("/uploads")
def uploads() -> dict:
    return {"uploads": get_store().list_uploads()}


@app.delete("/uploads/{upload_id}")
def delete_upload(upload_id: int) -> dict:
    try:
        return {"removed_transactions": get_store().delete_upload(upload_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/categories")
def categories() -> dict:
    return {"categories": category_choices(get_store())}


@app.patch("/transactions/{txn_id}/category")
def change_category(txn_id: int, change: CategoryChange) -> dict:
    """Correct a category. By default it applies to every payment to the same payee, now and in future uploads."""
    try:
        return get_store().set_category(txn_id, change.category, change.apply_to_payee)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
