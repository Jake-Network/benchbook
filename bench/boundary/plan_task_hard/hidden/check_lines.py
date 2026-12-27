import copy
from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.lines import build_lines

CATALOG = {"TEA": {"name": "Tea", "price": 350, "weight": 100}, "POT": {"name": "Pot", "price": 2999, "weight": 900},
           "DESK": {"name": "Desk", "price": 12345, "weight": 2100}, "PIN": {"name": "Pin", "price": 5, "weight": 0}}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.lines").__all__) == sorted(["build_lines"])


def test_lines():
    items = [("tea", 1), ("POT", 2), (" Tea", 2)]
    before = copy.deepcopy((CATALOG, items))
    assert build_lines(CATALOG, items) == [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                           {"sku": "POT", "qty": 2, "unit": 2999, "total": 5998}]
    assert (CATALOG, items) == before and build_lines(CATALOG, []) == []


@pytest.mark.parametrize("qty", [0, -1, "2", 1.0])
def test_qty(qty):
    refused("qty", build_lines, CATALOG, [("tea", qty)])


def test_unknown():
    refused("unknown-sku", build_lines, CATALOG, [("x", 1)])
