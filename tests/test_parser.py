import pytest

from app.parser import balance_check, parse_csv, parse_statement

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


ICICI_STYLE = b"""S No.,Value Date,Transaction Date,Cheque Number,Transaction Remarks,Withdrawal Amount (INR ),Deposit Amount (INR ),Balance (INR )
1,02/11/2026,02/11/2026,,UPI/SWIGGY/123,250.00,0.00,"9,750.00"
2,03/11/2026,03/11/2026,,NEFT-STIPEND,0.00,"5,000.00","14,750.00"
"""


def test_header_suffixes_like_inr_and_dr_cr_are_ignored():
    df = parse_csv(ICICI_STYLE)
    assert df["amount"].tolist() == [-250.0, 5000.0]
    assert df["balance"].tolist() == [9750.0, 14750.0]


def test_kotak_style_withdrawal_dr_deposit_cr():
    csv = b"Date,Description,Chq/Ref No,Withdrawal (Dr),Deposit (Cr),Balance\n01/01/2026,Rent,1,\"10,000.00\",,\"5,000.00\"\n"
    assert parse_csv(csv)["amount"].tolist() == [-10000.0]


def test_amounts_with_dr_cr_suffix():
    csv = b'Date,Narration,Amount,Balance\n01/01/2026,Coffee,"120.00 Dr","880.00 Cr"\n02/01/2026,Refund,"50.00Cr","930.00 Cr"\n'
    df = parse_csv(csv)
    assert df["amount"].tolist() == [-120.0, 50.0]
    assert df["balance"].tolist() == [880.0, 930.0]


def test_semicolon_and_tab_delimited():
    semi = b"Date;Description;Debit;Credit\n01/01/2026;Coffee;120;\n"
    tab = b"Date\tDescription\tDebit\tCredit\n01/01/2026\tCoffee\t120\t\n"
    assert parse_csv(semi)["amount"].tolist() == [-120.0]
    assert parse_csv(tab)["amount"].tolist() == [-120.0]


def test_newest_first_statement_keeps_same_day_order_and_reconciles():
    csv = (
        b"Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        b"05/01/2026,Third,30,,60\n"
        b"05/01/2026,Second,10,,90\n"
        b"04/01/2026,First,,100,100\n"
    )
    df = parse_csv(csv)
    assert df["description"].tolist() == ["First", "Second", "Third"]
    assert balance_check(df) == (2, 2)


def test_balance_check_catches_wrong_signs():
    df = parse_csv(b"Date,Description,Amount,Balance\n01/01/2026,A,-100,900\n02/01/2026,B,-100,1000\n")
    matched, total = balance_check(df)
    assert (matched, total) == (0, 1)


def test_balance_check_none_without_balance():
    assert balance_check(parse_csv(b"Date,Description,Amount\n01/01/2026,A,-100\n")) is None


def test_excel_with_preamble_and_real_dates(tmp_path):
    import pandas as pd

    path = tmp_path / "stmt.xlsx"
    rows = [
        ["Account Statement", None, None, None],
        ["Customer: TEST", None, None, None],
        ["Date", "Narration", "Withdrawal Amt.", "Deposit Amt."],
        [pd.Timestamp("2026-03-01"), "UPI-SWIGGY-x", 300, None],
        ["02/03/2026", "NEFT-STIPEND", None, 1000],
    ]
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    df = parse_statement("stmt.xlsx", path.read_bytes())
    assert df["amount"].tolist() == [-300.0, 1000.0]
    assert df.loc[1, "date"].month == 3 and df.loc[1, "date"].day == 2


def test_bad_excel_gives_clear_error():
    with pytest.raises(ValueError, match="Excel"):
        parse_statement("stmt.xlsx", b"not really excel")


def test_sample_file_reconciles_perfectly():
    from pathlib import Path

    sample = Path(__file__).resolve().parent.parent / "sample_data" / "sample_statement.csv"
    df = parse_statement(sample.name, sample.read_bytes())
    matched, total = balance_check(df)
    assert matched == total


def test_missing_columns_raises():
    with pytest.raises(ValueError):
        parse_csv(b"foo,bar\n1,2\n")


def test_unsupported_extension():
    with pytest.raises(ValueError):
        parse_statement("statement.xlsx", b"")
