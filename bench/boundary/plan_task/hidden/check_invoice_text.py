from shop.text import invoice_text


def test_rows():
    lines = [("tea", 2, 350), ("bag", 0, 100), ("desk", 1, 123450)]
    assert invoice_text(lines, "CA", "fiver") == (
        "2 x tea: $7.00\n1 x desk: $1,234.50\nDiscount: -$5.00\nTax: $102.01\nTotal: $1,338.51")


def test_no_discount_row_without_one():
    assert invoice_text([("tea", 1, 5)], "OR") == "1 x tea: $0.05\nTax: $0.00\nTotal: $0.05"
