from app.categorizer import classify


def test_known_merchant():
    assert classify("UPI-SWIGGY-swiggy@ybl-YESB0YBL-123456789012-Payment", -250) == ("Food Delivery", "Swiggy")


def test_subscription_beats_shopping():
    category, _ = classify("UPI-AMAZON PRIME-amazon@apl-123-Payment", -299)
    assert category == "Subscriptions"


def test_person_payment_falls_back_to_other_upi():
    category, merchant = classify("UPI-RAHUL SHARMA-rahul@okaxis-YESB0YBL-123-Payment", -300)
    assert category == "Other UPI Payments"
    assert merchant == "Rahul Sharma"


def test_word_boundaries_prevent_false_matches():
    category, _ = classify("UPI-STEAMED MOMOS-momo@ybl-123-Payment", -120)
    assert category != "Entertainment"


def test_income_rules():
    assert classify("NEFT CR-STIPEND-ACME LABS", 25000)[0] == "Salary & Stipend"
    assert classify("UPI-AMAZON-REFUND-123", 400)[0] == "Refunds & Cashback"
    assert classify("UPI-PRIYA SINGH-priya@okaxis-123", 200)[0] == "Received via UPI"


def test_atm_cash():
    assert classify("ATM WDL-CASH-123456", -2000) == ("Cash", "ATM Cash")


def test_bank_name_at_end_of_upi_line_is_not_the_payee():
    category, merchant = classify("UPI/P2M/670469492533/The Case Company /Pay Vi/AIRTEL PAYMENTS BANK", -169.8)
    assert category == "Other Shops (UPI)"
    assert merchant == "The Case Company"


def test_p2m_keyword_in_payee_still_matches():
    assert classify("UPI/P2M/628294873228/ZEPTO MARKETPLACE PRI/UPI/AXIS BANK ABR", -240.0)[0] == "Groceries"


def test_p2a_person_stays_other_upi_payments():
    assert classify("UPI/P2A/619044219084/RAVI SHANKAR JHA /UPI/HDFC BANK LTD", -50.0)[0] == "Other UPI Payments"


def test_truncated_names_are_merged_only_when_unique():
    import pandas as pd
    from app.categorizer import add_categories
    rows = ["UPI/P2A/1/ABHIMANU SHITAL BAGAL/UPI/HDFC", "UPI/P2A/2/ABHIMANU /HDFC/UPI/",
            "UPI/P2A/3/KALASH RIDDESH BORKAR/UPI/SBI", "UPI/P2A/4/KALASH RIDDESH SHARMA/UPI/SBI",
            "UPI/P2A/5/KALASH RIDDESH /UPI/SBI"]
    df = add_categories(pd.DataFrame({"description": rows, "amount": [-1.0] * 5}))
    assert list(df["merchant"][:2]) == ["Abhimanu Shital Bagal"] * 2
    assert df["merchant"][4] == "Kalash Riddesh"  # two longer candidates: left alone


def _shops(names):
    import pandas as pd
    from app.categorizer import add_categories
    rows = [f"UPI/P2M/{i}/{n.upper()}/UPI/HDFC BANK" for i, n in enumerate(names)]
    return add_categories(pd.DataFrame({"description": rows, "amount": [-50.0] * len(names)}))


def test_misspelled_shop_names_are_merged_to_the_common_spelling():
    df = _shops(["Rave Vending", "Rave Vending", "Rave Velding", "Zxq Traders"])
    assert list(df["merchant"][:3]) == ["Rave Vending"] * 3
    assert df["merchant"][3] == "Zxq Traders"


def test_shops_differing_by_a_digit_stay_separate():
    df = _shops(["Counter Shop 1", "Counter Shop 2"])
    assert set(df["merchant"]) == {"Counter Shop 1", "Counter Shop 2"}


def test_people_with_similar_names_are_never_merged():
    import pandas as pd
    from app.categorizer import add_categories
    rows = ["UPI/P2A/1/ROHAN MEHTA/UPI/SBI", "UPI/P2A/2/ROHAN MEHTRA/UPI/SBI"]
    df = add_categories(pd.DataFrame({"description": rows, "amount": [-10.0, -10.0]}))
    assert set(df["merchant"]) == {"Rohan Mehta", "Rohan Mehtra"}


def test_short_names_are_not_fuzzy_merged():
    df = _shops(["Qrs A1", "Qrs A2", "Zed P", "Zed Q"])
    assert len(set(df["merchant"])) == 4


def test_one_letter_apart_cases():
    from app.categorizer import _one_letter_apart as f
    assert f("Velding", "Vending") and f("Bakery", "Bakry") and f("Bakery", "Bakerry")
    assert not f("Shop 1", "Shop 2") and not f("Alpha", "Alpha") and not f("Abc Store", "Xyz Store")
