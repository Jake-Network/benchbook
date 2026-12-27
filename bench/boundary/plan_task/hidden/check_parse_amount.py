import pytest
from shop.amounts import parse_amount


@pytest.mark.parametrize(("text", "cents"), [
    ("12", 1200), ("12.5", 1250), ("12.50", 1250), ("1,234.50", 123450), ("  $7 ", 700), ("-$3.10", -310),
    ("-4", -400), ("1,234,567", 123456700), ("0.05", 5), ("1234", 123400)])
def test_accepts(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize("text", ["", "   ", "1,23", "1.234", "abc", "12,3456", ",123", "1,2345.00", "--1", "$"])
def test_refuses(text):
    with pytest.raises(ValueError):
        parse_amount(text)
