import re

_AMOUNT = re.compile(r"(-?)\$?(\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d{1,2}))?", re.ASCII)


def parse_amount(text):
    m = _AMOUNT.fullmatch(text.strip())
    if m is None:
        raise ValueError(f"not an amount: {text!r}")
    cents = int(m[2].replace(",", "")) * 100 + int((m[3] or "0").ljust(2, "0"))
    return -cents if m[1] else cents
