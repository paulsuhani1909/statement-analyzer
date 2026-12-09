"""FastAPI app.  Run with:  uvicorn app.main:app --reload"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from .service import analyze_bytes

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB is plenty for a statement
INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
SAMPLE_PATH = Path(__file__).resolve().parent.parent / "sample_data" / "sample_statement.csv"

app = FastAPI(
    title="Statement Analyzer",
    version="0.1.0",
    description="Upload a bank/UPI statement (CSV or PDF) and get categorized spending, "
                "recurring charges, a next-month forecast and an optional roast.",
)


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
) -> dict:
    """Analyze the bundled synthetic statement, so the UI can be tried without a real file."""
    if not SAMPLE_PATH.exists():
        raise HTTPException(status_code=404, detail="Sample statement missing. Run: python scripts/make_sample.py")
    return analyze_bytes(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), roast=roast, seed=seed)


@app.post("/analyze")
async def analyze(
    file: UploadFile = File(...),
    roast: bool = Query(True, description="Include roast mode commentary"),
    seed: int | None = Query(None, description="Seed for reproducible roast wording"),
    include_transactions: bool = Query(True, description="Include the categorized transaction list"),
) -> dict:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 5 MB).")
    try:
        # The statement is processed in memory and never stored or logged.
        return analyze_bytes(
            file.filename or "",
            content,
            roast=roast,
            seed=seed,
            include_transactions=include_transactions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
