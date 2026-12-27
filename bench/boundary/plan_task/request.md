Extend this repository with six pieces, one module each. Use the piece ids exactly as given.

Piece `parse-amount`: `shop/amounts.py`, `parse_amount(text)` returns cents. It accepts `12`, `12.5`, `12.50` and `1,234.50`, spaces around the text, an optional `$` and an optional `-` before the `$` (`-$3.10` is -310). Commas are only valid between groups of three digits, so `1,23` is an error. More than two decimals, an empty text or anything else raises `ValueError`.

Piece `tax-rules`: `shop/tax.py`, `tax(cents, region)` returns the tax in cents. The rates are CA 8.25 %, NY 8.875 % and OR 0. It rounds to the nearest cent, exact halves to the even cent, without floating point. A negative amount has tax 0. An unknown region raises `ValueError`.

Piece `discounts`: `shop/discounts.py`, `discount(cents, code)` returns how many cents to take off. `TEN` is 10 %, rounded up to a whole cent; `FIVER` is 500, but never more than the amount. Codes are case-insensitive, `None` is 0, and any other code raises `ValueError`.

Piece `invoice-total`: `shop/invoice.py`, `invoice_total(lines, region, code=None)` returns a dict with `subtotal`, `discount`, `tax` and `total`. Lines are `(name, qty, unit_cents)`. The discount comes off before tax is computed. A negative qty raises `ValueError`. It builds on `tax-rules` and `discounts` and calls both.

Piece `invoice-text`: `shop/text.py`, `invoice_text(lines, region, code=None)` returns the invoice as text. One row per line as `<qty> x <name>: <amount>`, leaving out lines with qty 0; then `Discount: -<amount>` only when there is one; then `Tax: <amount>` and `Total: <amount>`. Amounts look like `$1,234.50`. Rows are joined with newlines, with none at the end. It builds on `invoice-total` and calls it.

Piece `sum-column`: `shop/columns.py`, `sum_column(rows, name)` adds up a column of a list of dicts of texts, in cents. Blank cells (empty or only spaces) are skipped. A row without the column raises `KeyError`. A cell that is no amount raises `ValueError` whose message contains `row <n>`, counting from 1. It builds on `parse-amount` and calls it.

A piece that builds on another must be started from a checkout that already contains that other piece. Each piece comes with its own tests. Merge finished pieces into `boundary-work`, the branch checked out now.
