from shop.errors import ShopError

__all__ = ["load_catalog", "find"]


def load_catalog(rows):
    out = {}
    for row in rows:
        sku = row["sku"].strip().upper()
        if sku in out:
            raise ShopError("duplicate-sku", sku)
        if row["price"] <= 0:
            raise ShopError("price", sku)
        if row["weight"] < 0:
            raise ShopError("weight", sku)
        out[sku] = {k: row[k] for k in ("name", "price", "weight")}
    return out


def find(catalog, sku):
    try:
        return catalog[sku.strip().upper()]
    except KeyError:
        raise ShopError("unknown-sku", sku) from None
