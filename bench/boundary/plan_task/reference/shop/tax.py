RATES = {"CA": 8250, "NY": 8875, "OR": 0}  # per 100,000


def tax(cents, region):
    if region not in RATES:
        raise ValueError(f"unknown region: {region}")
    whole, rest = divmod(max(cents, 0) * RATES[region], 100_000)
    return whole + (rest > 50_000 or (rest == 50_000 and whole % 2 == 1))
