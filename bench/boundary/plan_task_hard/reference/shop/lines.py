from shop.catalog import find
from shop.errors import ShopError

__all__ = ["build_lines"]


def build_lines(catalog, items):
    out = {}
    for sku, qty in items:
        price = find(catalog, sku)["price"]
        if not isinstance(qty, int) or qty < 1:
            raise ShopError("qty", f"{sku}: {qty!r}")
        line = out.setdefault(sku.strip().upper(), {"sku": sku.strip().upper(), "qty": 0, "unit": price, "total": 0})
        line["qty"] += qty
        line["total"] = line["qty"] * price
    return list(out.values())
