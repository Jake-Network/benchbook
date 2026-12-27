from shop.basket import add_line


def test_add_line_leaves_the_basket_alone():
    basket = []
    assert add_line(basket, "tea", 2, 350) == [("tea", 2, 350)]
    assert basket == []
