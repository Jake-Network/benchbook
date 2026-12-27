from shop.errors import ShopError


def test_the_code_is_kept():
    assert ShopError("qty", "no such quantity").code == "qty"
