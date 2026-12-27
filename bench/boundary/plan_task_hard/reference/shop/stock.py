from shop.errors import ShopError

__all__ = ["reserve"]


def reserve(stock, lines):
    short = sorted(line["sku"] for line in lines if stock.get(line["sku"], 0) < line["qty"])
    if short:
        raise ShopError("stock", ", ".join(short))
    taken = {line["sku"]: line["qty"] for line in lines}
    return {sku: n - taken.get(sku, 0) for sku, n in stock.items()}
