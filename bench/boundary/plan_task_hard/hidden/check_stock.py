import copy
from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.stock import reserve


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.stock").__all__) == sorted(["reserve"])


def line(sku, qty):
    return {"sku": sku, "qty": qty, "unit": 1, "total": qty}


def test_reserve():
    stock, lines = {"TEA": 3, "POT": 1, "PIN": 9}, [line("TEA", 3), line("POT", 1)]
    before = copy.deepcopy((stock, lines))
    assert reserve(stock, lines) == {"TEA": 0, "POT": 0, "PIN": 9}
    assert (stock, lines) == before


def test_all_the_short_ones():
    assert "A, B, Z" in refused("stock", reserve, {"Z": 1, "A": 0, "C": 5}, [line(s, 2) for s in ("Z", "C", "B", "A")])
