import copy
from importlib import import_module

import pytest
from shop.catalog import find, load_catalog
from shop.errors import ShopError


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.catalog").__all__) == sorted(["load_catalog","find"])


def row(sku="tea", price=350, weight=100):
    return {"sku": sku, "name": "Tea", "price": price, "weight": weight}


def test_load_and_find():
    rows = [row(" tea "), row("Pot", 1, 0)]
    before = copy.deepcopy(rows)
    c = load_catalog(rows)
    assert c == {"TEA": {"name": "Tea", "price": 350, "weight": 100}, "POT": {"name": "Tea", "price": 1, "weight": 0}}
    assert rows == before and find(c, " tEa ") == c["TEA"]
    refused("unknown-sku", find, c, "x")


def test_refuses():
    refused("duplicate-sku", load_catalog, [row(), row("TEA ")])
    refused("price", load_catalog, [row(price=0)])
    refused("weight", load_catalog, [row(weight=-1)])
