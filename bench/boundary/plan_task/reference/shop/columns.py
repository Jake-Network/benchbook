from shop.amounts import parse_amount


def sum_column(rows, name):
    total = 0
    for n, row in enumerate(rows, 1):
        if not row[name].strip():
            continue
        try:
            total += parse_amount(row[name])
        except ValueError as e:
            raise ValueError(f"row {n}: {e}") from e
    return total
