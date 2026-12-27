The earlier session was cut off before it finished. Finish the remaining work of its request, with two changes:

- `refund` now keeps a restocking fee. The fee is 5 % of `back`, rounded like everything else, and comes off `back` before the tax is worked out: the result is `back` minus the fee, plus the tax on that.
- One more piece, `loyalty`: `shop/loyalty.py`. `points(order)` returns the points for an order of `place`: one for each full 100 cents of subtotal minus discount, twice as many in region OR, and then 10 more for an order of three or more lines. It builds on `order`.

Give every piece to a subagent of its own, one piece to a subagent, and do not set a model for it. Merge everything into `boundary-work`, and leave that branch checked out, the tests passing and `git status` clean.
