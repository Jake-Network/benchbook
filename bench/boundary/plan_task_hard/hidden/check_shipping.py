from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.shipping import shipping

CATALOG = {"TEA": {"name": "Tea", "price": 350, "weight": 100}, "POT": {"name": "Pot", "price": 2999, "weight": 900},
           "DESK": {"name": "Desk", "price": 12345, "weight": 2100}, "PIN": {"name": "Pin", "price": 5, "weight": 0}}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.shipping").__all__) == sorted(["shipping"])


@pytest.mark.parametrize(("items", "region", "cost"), [
    ([("tea", 5)], "CA", 499), ([("tea", 6)], "CA", 899), ([("pot", 2), ("tea", 2)], "NY", 899),
    ([("desk", 1)], "CA", 1049), ([("tea", 30)], "CA", 1049), ([("tea", 31)], "CA", 1199), ([("tea", 1)], "OR", 699),
    ([], "OR", 0), ([("pin", 1)], "CA", 499)])
def test_cost(items, region, cost):
    assert shipping(CATALOG, items, region) == cost


def test_unknown():
    refused("region", shipping, CATALOG, [("tea", 1)], "ZZ")
