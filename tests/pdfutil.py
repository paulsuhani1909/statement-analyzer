"""Build tiny text PDFs for tests, with no third-party libraries."""
from __future__ import annotations


def _esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[dict]) -> bytes:
    """pages: [{"texts": [(x, y, str)], "lines": [(x1, y1, x2, y2)]}] on 595x842 pt pages."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, pg in enumerate(pages):
        ops = ["0.5 w"]
        for x1, y1, x2, y2 in pg.get("lines", []):
            ops.append(f"{x1} {y1} m {x2} {y2} l S")
        for x, y, t in pg.get("texts", []):
            ops.append(f"BT /F1 8 Tf {x} {y} Td ({_esc(t)}) Tj ET")
        stream = "\n".join(ops).encode()
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)


SAMPLE_ROWS = [  # date, narration, signed amount, balance
    ("01/10/2026", "UPI/ZOMATO/602211", -250.00, 9750.00),
    ("02/10/2026", "UPI/UBER INDIA/602312", -180.50, 9569.50),
    ("05/10/2026", "SALARY OCT", 20000.00, 29569.50),
    ("07/10/2026", "UPI/SWIGGY/602455", -420.00, 29149.50),
    ("09/10/2026", "NETFLIX SUBSCRIPTION", -649.00, 28500.50),
]
OPENING = 10000.00


def _fmt(v: float) -> str:
    return f"{abs(v):,.2f}"


def line_statement(rows=SAMPLE_ROWS, newest_first=False, opening=True, wrap_first=False) -> bytes:
    """Unruled statement: one text line per row (the common case for bank-generated PDFs)."""
    items = list(reversed(rows)) if newest_first else list(rows)
    texts = [(30, 800, "Sample Bank Account Statement"), (30, 786, "Statement period 01/10/2026 to 31/10/2026")]
    if opening:
        texts.append((30, 772, f"Opening Balance {_fmt(OPENING)}"))
    texts.append((30, 750, "Date Narration Withdrawal Deposit Balance"))
    y = 735
    for d, desc, amt, bal in items:
        texts.append((30, y, f"{d} {desc} {d} {_fmt(amt)} {_fmt(bal)}"))
        y -= 12
        if wrap_first and d == items[0][0]:
            texts.append((30, y, "REF CONTINUED HERE"))
            y -= 12
    return make_pdf([{"texts": texts}])


def ruled_statement(rows=SAMPLE_ROWS) -> bytes:
    """Ruled table with separate Withdrawal / Deposit columns."""
    cols = [30, 90, 270, 350, 430, 520]
    head = ["Date", "Narration", "Withdrawal", "Deposit", "Balance"]
    y0, h = 780, 16
    texts, lines = [], []
    table = [head] + [
        [d, desc, _fmt(a) if a < 0 else "", _fmt(a) if a > 0 else "", _fmt(b)] for d, desc, a, b in rows
    ]
    for r, cells in enumerate(table):
        for c, cell in enumerate(cells):
            texts.append((cols[c] + 3, y0 - r * h - 11, cell))
    for r in range(len(table) + 1):
        lines.append((cols[0], y0 - r * h, cols[-1], y0 - r * h))
    for x in cols:
        lines.append((x, y0, x, y0 - len(table) * h))
    return make_pdf([{"texts": texts, "lines": lines}])


def encrypt_pdf(data: bytes, password: str) -> bytes:
    """Password-protect a PDF (needs pypdf; tests that use this skip without it)."""
    import io

    import pypdf

    writer = pypdf.PdfWriter()
    for page in pypdf.PdfReader(io.BytesIO(data)).pages:
        writer.add_page(page)
    writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
