from shop.errors import ShopError
from shop.regions import tax

__all__ = ["refund"]


def refund(order, sku, qty):
    line = next((x for x in order["lines"] if x["sku"] == sku.strip().upper()), None)
    if line is None:
        raise ShopError("unknown-sku", sku)
    if not isinstance(qty, int) or not 1 <= qty <= line["qty"]:
        raise ShopError("qty", f"{qty!r}")
    goods, subtotal = qty * line["unit"], order["subtotal"]
    back = goods - (order["discount"] * goods * 2 + subtotal) // (2 * subtotal)
    back -= (back * 2 + 20) // 40
    return back + tax(back, order["region"])
