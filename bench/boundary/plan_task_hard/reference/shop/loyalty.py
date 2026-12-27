__all__ = ["points"]


def points(order):
    n = (order["subtotal"] - order["discount"]) // 100
    return n * (2 if order["region"] == "OR" else 1) + (10 if len(order["lines"]) >= 3 else 0)
