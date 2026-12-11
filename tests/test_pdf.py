import pytest

from app.parser import balance_check, parse_pdf, parse_statement
from tests.pdfutil import SAMPLE_ROWS, line_statement, make_pdf, ruled_statement


def _check(df):
    assert len(df) == len(SAMPLE_ROWS)
    assert list(df["amount"]) == [r[2] for r in SAMPLE_ROWS]
    assert balance_check(df) == (len(SAMPLE_ROWS) - 1, len(SAMPLE_ROWS) - 1)


def test_unruled_line_statement():
    _check(parse_pdf(line_statement()))


def test_newest_first_line_statement():
    _check(parse_pdf(line_statement(newest_first=True)))


def test_without_opening_balance_uses_keywords_for_first_row():
    _check(parse_pdf(line_statement(opening=False)))


def test_wrapped_narration_is_joined():
    df = parse_pdf(line_statement(wrap_first=True))
    assert "REF CONTINUED HERE" in df["description"].iloc[0]
    _check(df)


def test_ruled_table_with_separate_columns():
    _check(parse_pdf(ruled_statement()))


def test_value_date_and_reference_not_in_description():
    df = parse_pdf(line_statement())
    assert df["description"].iloc[0] == "UPI/ZOMATO/602211"


def test_parse_statement_routes_pdf():
    _check(parse_statement("stmt.pdf", line_statement()))


def test_scanned_pdf_gives_clear_error():
    blank = make_pdf([{"texts": []}])
    with pytest.raises(ValueError, match="scan"):
        parse_pdf(blank)


def test_garbage_is_a_friendly_error():
    with pytest.raises(ValueError, match="Could not open"):
        parse_pdf(b"not a pdf at all")


def test_text_without_transactions():
    with pytest.raises(ValueError, match="Could not find transactions"):
        parse_pdf(make_pdf([{"texts": [(30, 800, "Hello world, nothing here")]}]))


def test_password_protected_pdf():
    pypdf = pytest.importorskip("pypdf")
    import io

    reader = pypdf.PdfReader(io.BytesIO(line_statement()))
    writer = pypdf.PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("secret123")
    buf = io.BytesIO()
    writer.write(buf)
    locked = buf.getvalue()
    with pytest.raises(ValueError, match="password"):
        parse_pdf(locked)
    with pytest.raises(ValueError, match="password"):
        parse_pdf(locked, password="wrong")
    _check(parse_pdf(locked, password="secret123"))


def test_service_passes_password_to_pdf_parser():
    pypdf = pytest.importorskip("pypdf")
    import io

    from app.service import analyze_bytes

    reader = pypdf.PdfReader(io.BytesIO(line_statement()))
    writer = pypdf.PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("pw1234")
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(ValueError, match="password"):
        analyze_bytes("s.pdf", buf.getvalue())
    result = analyze_bytes("s.pdf", buf.getvalue(), password="pw1234")
    assert result["report"]["summary"]["transactions"] == len(SAMPLE_ROWS)
