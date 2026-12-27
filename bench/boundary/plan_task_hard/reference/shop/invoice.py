from shop.money import format_money

__all__ = ["invoice"]


def invoice(order):
    rows = [f"{x['qty']} x {x['sku']} @ {format_money(x['unit'])}: {format_money(x['total'])}" for x in order["lines"]]
    rows.append(f"Subtotal: {format_money(order['subtotal'])}")
    if order["discount"]:
        rows.append(f"Discount: -{format_money(order['discount'])}")
    rows.append(f"Shipping: {format_money(order['shipping']) if order['shipping'] else 'free'}")
    rows.append(f"Tax ({order['region']}): {format_money(order['tax'])}")
    rows.append(f"Total: {format_money(order['total'])}")
    return "\n".join(rows)
