import copy
from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.order import place

CATALOG = {"TEA": {"name": "Tea", "price": 350, "weight": 100}, "POT": {"name": "Pot", "price": 2999, "weight": 900},
           "DESK": {"name": "Desk", "price": 12345, "weight": 2100}, "PIN": {"name": "Pin", "price": 5, "weight": 0}}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.order").__all__) == sorted(["place"])


def test_place():
    items = [("tea", 1), ("pot", 1), ("tea", 2)]
    before = copy.deepcopy((CATALOG, items))
    assert place(CATALOG, items, "CA", "ten") == {
        "region": "CA", "lines": [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                  {"sku": "POT", "qty": 1, "unit": 2999, "total": 2999}],
        "subtotal": 4049, "discount": 405, "shipping": 899, "tax": 301, "total": 4844}
    assert (CATALOG, items) == before


def test_free_shipping_is_after_the_discount():
    assert place(CATALOG, [("desk", 1)], "OR")["shipping"] == 0
    assert place(CATALOG, [("desk", 1)], "OR", "LESS-23.45")["shipping"] == 0
    assert place(CATALOG, [("desk", 1)], "OR", "LESS-23.46")["shipping"] == 1249


def test_refuses():
    refused("empty", place, CATALOG, [], "CA")
    refused("region", place, CATALOG, [("desk", 1)], "ZZ")
