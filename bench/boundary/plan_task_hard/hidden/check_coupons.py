from importlib import import_module

import pytest
from shop.coupons import coupon
from shop.errors import ShopError


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.coupons").__all__) == sorted(["coupon"])


@pytest.mark.parametrize(("cents", "code", "off"), [
    (1000, "TEN", 100), (1004, "ten", 100), (1005, "TEN", 101), (1000, None, 0), (1000, "less-5", 500),
    (1000, "LESS-2.50", 250), (300, "LESS-5", 300), (10**17 + 5, "TEN", 10**16 + 1)])
def test_codes(cents, code, off):
    assert coupon(cents, code) == off


@pytest.mark.parametrize("code", ["FREE", "", "LESS-", "LESS-x", "LESS--5"])
def test_refuses(code):
    refused("coupon", coupon, 1000, code)
