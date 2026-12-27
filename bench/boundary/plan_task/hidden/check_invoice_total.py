import pytest
from shop.invoice import invoice_total

LINES = [("tea", 2, 350), ("pot", 1, 2999), ("bag", 0, 100)]


def test_discount_before_tax():
    assert invoice_total(LINES, "CA", "TEN") == {"subtotal": 3699, "discount": 370, "tax": 275, "total": 3604}


def test_plain_and_empty():
    assert invoice_total(LINES, "OR") == {"subtotal": 3699, "discount": 0, "tax": 0, "total": 3699}
    assert invoice_total([], "NY", "FIVER") == {"subtotal": 0, "discount": 0, "tax": 0, "total": 0}


def test_negative_qty():
    with pytest.raises(ValueError):
        invoice_total([("tea", -1, 350)], "CA")
