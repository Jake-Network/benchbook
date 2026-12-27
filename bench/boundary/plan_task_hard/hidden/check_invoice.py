from importlib import import_module

import pytest
from shop.errors import ShopError
from shop.invoice import invoice

ORDER = {"region": "CA", "lines": [{"sku": "TEA", "qty": 3, "unit": 350, "total": 1050},
                                   {"sku": "POT", "qty": 1, "unit": 2999, "total": 2999}],
         "subtotal": 4049, "discount": 405, "shipping": 899, "tax": 301, "total": 4844}


def refused(code, call, *args):
    with pytest.raises(ShopError) as e:
        call(*args)
    assert e.value.code == code
    return str(e.value)


def test_all():
    assert sorted(import_module("shop.invoice").__all__) == sorted(["invoice"])


def test_text():
    assert invoice(ORDER) == (
        "3 x TEA @ $3.50: $10.50\n1 x POT @ $29.99: $29.99\nSubtotal: $40.49\nDiscount: -$4.05\nShipping: $8.99\n"
        "Tax (CA): $3.01\nTotal: $48.44")
    plain = invoice({**ORDER, "discount": 0, "shipping": 0, "region": "OR", "tax": 0, "total": 404900})
    assert plain.splitlines()[2:] == ["Subtotal: $40.49", "Shipping: free", "Tax (OR): $0.00", "Total: $4,049.00"]
