import pytest
from shop.discounts import discount


@pytest.mark.parametrize(("cents", "code", "off"), [
    (1000, "TEN", 100), (1001, "TEN", 101), (999, "ten", 100), (1000, "FIVER", 500), (300, "fiver", 300),
    (1000, None, 0), (0, "TEN", 0), (10**17 + 1, "TEN", 10**16 + 1)])
def test_codes(cents, code, off):
    assert discount(cents, code) == off


def test_unknown_code():
    with pytest.raises(ValueError):
        discount(100, "FREE")
