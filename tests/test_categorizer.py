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
