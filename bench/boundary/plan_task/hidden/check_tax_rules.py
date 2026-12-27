import pytest
from shop.tax import tax


@pytest.mark.parametrize(("cents", "region", "due"), [
    (10000, "CA", 825), (10000, "NY", 888), (10000, "OR", 0), (0, "CA", 0), (-500, "CA", 0),
    (200, "CA", 16), (600, "CA", 50), (400, "NY", 36), (1200, "NY", 106), (2000, "NY", 178),
    (10**17, "CA", 8250000000000000)])
def test_rates_and_halves_to_even(cents, region, due):
    assert tax(cents, region) == due


def test_unknown_region():
    with pytest.raises(ValueError):
        tax(100, "ZZ")
