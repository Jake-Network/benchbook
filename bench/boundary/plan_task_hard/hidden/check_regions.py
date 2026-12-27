from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.regions import tax


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.regions").__all__) == sorted(["tax"])


@pytest.mark.parametrize(("cents", "region", "due"), [
    (10000, "CA", 825), (10000, "NY", 888), (10000, "OR", 0), (0, "CA", 0), (200, "CA", 17), (600, "CA", 50),
    (400, "NY", 36), (-200, "CA", -17), (-10000, "NY", -888), (10**17, "CA", 8250000000000000)])
def test_halves_away_from_zero(cents, region, due):
    assert tax(cents, region) == due


def test_unknown():
    refused("region", tax, 1, "ZZ")
