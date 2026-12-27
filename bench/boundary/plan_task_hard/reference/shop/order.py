from shop.coupons import coupon
from shop.errors import ShopError
from shop.lines import build_lines
from shop.regions import tax
from shop.shipping import shipping

__all__ = ["place"]


def place(catalog, items, region, code=None):
    if not items:
        raise ShopError("empty")
    lines = build_lines(catalog, items)
    subtotal = sum(line["total"] for line in lines)
    discount = coupon(subtotal, code)
    goods = subtotal - discount
    due = tax(goods, region)
    cost = 0 if goods >= 10000 else shipping(catalog, items, region)
    return {"region": region, "lines": lines, "subtotal": subtotal, "discount": discount, "shipping": cost,
            "tax": due, "total": goods + cost + due}
