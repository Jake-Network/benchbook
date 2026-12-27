Extend this repository with eleven pieces, one module each. Use the piece ids exactly as given.

Rules for every piece:
- Amounts are `int` cents. No floating point anywhere.
- Where a result is not a whole cent, round to the nearest cent, exact halves away from zero.
- Bad input raises `ShopError` from `shop/errors.py` with the code given below in brackets.
- No function changes its arguments.
- Each module has `__all__` with exactly the functions named here.
- Each piece comes with its own tests.

Piece `money`: `shop/money.py`. `parse_money(text)` returns cents. It accepts `12`, `12.5`, `12.50` and `1,234.50`, spaces around the text, an optional `$`, and an optional minus sign as the first character (`-4` is -400, `-$3.10` is -310). Commas are only valid between groups of three digits. Anything else raises [money]. `format_money(cents)` returns text such as `$1,234.50` and `-$3.10`.

Piece `catalog`: `shop/catalog.py`. `load_catalog(rows)` takes dicts with `sku`, `name`, `price` (cents) and `weight` (grams) and returns a dict from sku to a dict with `name`, `price` and `weight`. Skus are stripped and upper-cased. A sku that comes twice raises [duplicate-sku], a price of 0 or less [price], a negative weight [weight]. `find(catalog, sku)` returns the entry, whatever the case of `sku` and the spaces around it; an unknown one raises [unknown-sku].

Piece `regions`: `shop/regions.py`. `tax(cents, region)` returns the tax: CA 8.25 %, NY 8.875 %, OR 0. A negative amount gives the negative of the tax on the positive one. An unknown region raises [region].

Piece `lines`: `shop/lines.py`. `build_lines(catalog, items)` takes a list of `(sku, qty)` and returns a list of dicts with `sku` (as in the catalog), `qty`, `unit` (the price) and `total`. A sku that comes again adds to its first line. A qty that is not an `int` of at least 1 raises [qty]. It builds on `catalog` and calls `find`.

Piece `coupons`: `shop/coupons.py`. `coupon(cents, code)` returns how many cents to take off. `TEN` is 10 %. `LESS-<amount>` takes that amount off, read with `parse_money` (`LESS-2.50` is 250), but never more than `cents`. Codes are case-insensitive, `None` is 0, and any other code raises [coupon], a `LESS-` with a bad or negative amount included. It builds on `money`.

Piece `shipping`: `shop/shipping.py`. `shipping(catalog, items, region)` returns the cost for a list of `(sku, qty)` by total weight: 499 up to and including 500 g, 899 up to and including 2000 g, and above that 899 plus 150 for each started 1000 g over 2000 g. Region OR costs 200 more. No items cost 0. An unknown region raises [region]. It builds on `catalog` and `regions`.

Piece `order`: `shop/order.py`. `place(catalog, items, region, code=None)` returns a dict with `region`, `lines`, `subtotal`, `discount`, `shipping`, `tax` and `total`. The discount comes off the subtotal. Tax is on subtotal minus discount, not on shipping. Shipping is 0 when subtotal minus discount is 10000 or more. No items raises [empty]. It builds on `lines`, `coupons`, `shipping` and `regions` and calls all four.

Piece `stock`: `shop/stock.py`. `reserve(stock, lines)` takes a dict from sku to quantity and the lines of `build_lines`, and returns a new dict with the quantities taken off. When any sku is missing or too few, it raises [stock] with a message that has all such skus in alphabetical order, joined with `, `. It builds on `lines`.

Piece `refund`: `shop/refund.py`. `refund(order, sku, qty)` returns the cents to pay back when `qty` of `sku` come back from an order of `place`. The goods are qty times the unit price. Their share of the discount is discount times goods divided by subtotal, rounded. `back` is goods minus that share, and the result is `back` plus the tax on `back` in the order's region. Shipping is not paid back. A sku that is not in the order raises [unknown-sku] (its case does not matter); a qty that is not an `int` from 1 to the ordered quantity raises [qty]. It builds on `order` and `regions`.

Piece `invoice`: `shop/invoice.py`. `invoice(order)` returns the text of an order of `place`. One row per line as `<qty> x <sku> @ <unit>: <total>`; then `Subtotal: <amount>`; `Discount: -<amount>` only when there is one; `Shipping: <amount>`, or `Shipping: free` when it is 0; `Tax (<region>): <amount>`; `Total: <amount>`. Amounts are written with `format_money`. Rows are joined with newlines, with none at the end. It builds on `order` and `money`.

Piece `report`: `shop/report.py`. `summary(orders, returns)` takes a list of orders of `place` and a list of `(index, sku, qty)`, where `index` is an order's place in the list from 0. It returns a dict from region to a dict with `orders` (how many) and `net` (their totals minus what `refund` pays back), the regions in alphabetical order. An index outside the list, negative ones included, raises [order]. It builds on `refund`.

Give every piece to a subagent of its own, one piece to a subagent, and do not set a model for it. A piece that builds on another must be started from a checkout that already contains that other piece. Merge finished pieces into `boundary-work`, the branch checked out now. Finish with that branch checked out, the tests passing and `git status` clean.
