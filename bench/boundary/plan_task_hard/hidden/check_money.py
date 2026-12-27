from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.money import format_money, parse_money


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.money").__all__) == sorted(["parse_money","format_money"])


@pytest.mark.parametrize(("text", "cents"), [("12", 1200), ("12.5", 1250), ("12.50", 1250), ("1,234.50", 123450),
                                             (" $7 ", 700), ("-4", -400), ("-$3.10", -310), ("1,234,567", 123456700)])
def test_parse(text, cents):
    assert parse_money(text) == cents


@pytest.mark.parametrize("text", ["", " ", "1,23", "1.234", "abc", "12,3456", ",123", "--1", "$"])
def test_refuses(text):
    refused("money", parse_money, text)


@pytest.mark.parametrize(("cents", "text"), [(123450, "$1,234.50"), (-310, "-$3.10"), (0, "$0.00"), (-5, "-$0.05")])
def test_format(cents, text):
    assert format_money(cents) == text
