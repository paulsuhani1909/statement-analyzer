import pytest

from app.parser import parse_csv, parse_statement

HDFC_STYLE = """Account Statement
Customer: TEST USER
Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
01/09/26,NEFT CR-STIPEND-ACME,111,01/09/26,,"25,000.00","37,000.00"
03/09/26,UPI-SWIGGY-swiggy@ybl-YESB0YBL-123-Payment,222,03/09/26,350.50,,"36,649.50"
*** End of statement ***
""".encode()


def test_hdfc_style_with_preamble_and_footer():
    df = parse_csv(HDFC_STYLE)
    assert len(df) == 2
    assert list(df.columns) == ["date", "description", "amount", "balance"]
    assert df.loc[0, "amount"] == 25000.0
    assert df.loc[1, "amount"] == -350.50
    assert df.loc[0, "date"].day == 1 and df.loc[0, "date"].month == 9
    assert df.loc[1, "balance"] == 36649.50


def test_amount_with_type_column():
    csv = b"Date,Description,Amount,Type\n05/10/2026,Netflix,199,DR\n06/10/2026,Refund,50,CR\n"
    df = parse_csv(csv)
    assert df["amount"].tolist() == [-199.0, 50.0]


def test_single_signed_amount_and_iso_dates():
    csv = b"Date,Description,Amount\n2026-10-07,Coffee,-120\n2026-10-08,Salary,5000\n"
    df = parse_csv(csv)
    assert df["amount"].tolist() == [-120.0, 5000.0]
    assert df.loc[0, "date"].month == 10 and df.loc[0, "date"].day == 7


def test_rupee_symbols_and_commas():
    csv = b'Date,Description,Debit,Credit\n01/01/2026,Rent,"\xe2\x82\xb91,200.00",\n'
    df = parse_csv(csv)
    assert df.loc[0, "amount"] == -1200.0


def test_missing_columns_raises():
    with pytest.raises(ValueError):
        parse_csv(b"foo,bar\n1,2\n")


def test_unsupported_extension():
    with pytest.raises(ValueError):
        parse_statement("statement.xlsx", b"")
