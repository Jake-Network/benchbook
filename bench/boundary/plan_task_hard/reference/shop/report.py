from shop.errors import ShopError
from shop.refund import refund

__all__ = ["summary"]


def summary(orders, returns):
    out = {r: {"orders": 0, "net": 0} for r in sorted({o["region"] for o in orders})}
    for o in orders:
        out[o["region"]]["orders"] += 1
        out[o["region"]]["net"] += o["total"]
    for index, sku, qty in returns:
        if not 0 <= index < len(orders):
            raise ShopError("order", str(index))
        out[orders[index]["region"]]["net"] -= refund(orders[index], sku, qty)
    return out
