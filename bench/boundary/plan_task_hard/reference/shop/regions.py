from shop.errors import ShopError

__all__ = ["tax"]
_RATES = {"CA": 8250, "NY": 8875, "OR": 0}  # per 100,000


def tax(cents, region):
    if region not in _RATES:
        raise ShopError("region", region)
    due = (abs(cents) * _RATES[region] * 2 + 100_000) // 200_000
    return -due if cents < 0 else due
