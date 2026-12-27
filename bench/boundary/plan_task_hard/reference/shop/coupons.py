from shop.errors import ShopError
from shop.money import parse_money

__all__ = ["coupon"]


def coupon(cents, code):
    if code is None:
        return 0
    name = code.upper()
    if name == "TEN":
        return (cents * 2 + 10) // 20
    if name.startswith("LESS-"):
        try:
            off = parse_money(name[5:])
        except ShopError:
            off = -1
        if off >= 0 and not name[5:].strip().startswith("-"):
            return min(off, cents)
    raise ShopError("coupon", code)
