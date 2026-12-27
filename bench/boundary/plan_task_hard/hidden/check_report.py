from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.refund import refund
from shop.report import summary

ORDER = {"region": "CA", "lines": [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                   {"sku": "POT", "qty": 1, "unit": 2999, "total": 2999}],
         "subtotal": 4049, "discount": 405, "shipping": 899, "tax": 301, "total": 4844}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.report").__all__) == sorted(["summary"])


def test_summary():
    orders = [ORDER, {**ORDER, "region": "OR", "tax": 0, "total": 4543}, ORDER]
    got = summary(orders, [(1, "tea", 1), (2, "pot", 1)])
    assert got == {"CA": {"orders": 2, "net": 2 * 4844 - refund(ORDER, "pot", 1)},
                   "OR": {"orders": 1, "net": 4543 - refund(orders[1], "tea", 1)}}
    assert list(summary([orders[1], ORDER], [])) == ["CA", "OR"] and summary([], []) == {}


@pytest.mark.parametrize("index", [1, -1])
def test_index(index):
    refused("order", summary, [ORDER], [(index, "tea", 1)])
