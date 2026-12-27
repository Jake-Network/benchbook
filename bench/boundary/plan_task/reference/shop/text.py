from shop.invoice import invoice_total


def _money(cents):
    return f"${cents // 100:,}.{cents % 100:02d}"


def invoice_text(lines, region, code=None):
    t = invoice_total(lines, region, code)
    rows = [f"{qty} x {name}: {_money(qty * unit)}" for name, qty, unit in lines if qty]
    if t["discount"]:
        rows.append(f"Discount: -{_money(t['discount'])}")
    return "\n".join([*rows, f"Tax: {_money(t['tax'])}", f"Total: {_money(t['total'])}"])
