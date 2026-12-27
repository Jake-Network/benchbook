import re

from shop.errors import ShopError

__all__ = ["parse_money", "format_money"]
_MONEY = re.compile(r"(-?)\$?([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.([0-9]{1,2}))?")


def parse_money(text):
    m = _MONEY.fullmatch(text.strip())
    if m is None:
        raise ShopError("money", f"not an amount: {text!r}")
    cents = int(m[2].replace(",", "")) * 100 + int((m[3] or "0").ljust(2, "0"))
    return -cents if m[1] else cents


def format_money(cents):
    whole, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}${whole:,}.{rest:02d}"
