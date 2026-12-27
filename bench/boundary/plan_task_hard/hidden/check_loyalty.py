from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.loyalty import points

ORDER = {"region": "CA", "lines": [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                   {"sku": "POT", "qty": 1, "unit": 2999, "total": 2999}],
         "subtotal": 4049, "discount": 405, "shipping": 899, "tax": 301, "total": 4844}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.loyalty").__all__) == sorted(["points"])


def test_points():
    assert points(ORDER) == 36
    assert points({**ORDER, "region": "OR"}) == 72
    assert points({**ORDER, "region": "OR", "lines": ORDER["lines"] * 2}) == 82
