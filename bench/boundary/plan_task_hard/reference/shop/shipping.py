from shop.catalog import find
from shop.regions import tax

__all__ = ["shipping"]


def shipping(catalog, items, region):
    tax(0, region)  # refuses an unknown region
    if not items:
        return 0
    grams = sum(find(catalog, sku)["weight"] * qty for sku, qty in items)
    cost = 499 if grams <= 500 else 899 if grams <= 2000 else 899 + 150 * -(-(grams - 2000) // 1000)
    return cost + (200 if region == "OR" else 0)
