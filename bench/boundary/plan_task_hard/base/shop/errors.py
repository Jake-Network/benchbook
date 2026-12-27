"""The error of every helper."""

__all__ = ["ShopError"]


class ShopError(Exception):
    """Bad input. `code` says which kind; the message is for people."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
