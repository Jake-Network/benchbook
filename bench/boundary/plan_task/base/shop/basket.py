"""What a customer is about to buy."""


def add_line(basket: list, name: str, qty: int, unit_cents: int) -> list:
    """A new basket with one more (name, qty, unit_cents) line."""
    return [*basket, (name, qty, unit_cents)]
