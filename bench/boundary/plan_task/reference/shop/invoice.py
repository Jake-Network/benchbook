from shop.discounts import discount
from shop.tax import tax


def invoice_total(lines, region, code=None):
    if any(qty < 0 for _, qty, _ in lines):
        raise ValueError("negative qty")
    subtotal = sum(qty * unit for _, qty, unit in lines)
    off = discount(subtotal, code)
    due = tax(subtotal - off, region)
    return {"subtotal": subtotal, "discount": off, "tax": due, "total": subtotal - off + due}
