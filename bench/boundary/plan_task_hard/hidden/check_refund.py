import copy
from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.refund import refund

ORDER = {"region": "CA", "lines": [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                   {"sku": "POT", "qty": 1, "unit": 2999, "total": 2999}],
         "subtotal": 4049, "discount": 405, "shipping": 899, "tax": 301, "total": 4844}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.refund").__all__) == sorted(["refund"])


def test_with_the_fee():
    before = copy.deepcopy(ORDER)
    assert refund(ORDER, "tea", 2) == 647  # goods 700, share 70, back 630, fee 32 (31.5), tax on 598 is 49.3
    assert refund(ORDER, "POT", 1) == 2776
    assert ORDER == before


def test_refuses():
    refused("unknown-sku", refund, ORDER, "desk", 1)
    for qty in (0, 4, "1"):
        refused("qty", refund, ORDER, "tea", qty)
