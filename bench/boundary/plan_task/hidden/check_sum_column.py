import pytest
from shop.columns import sum_column


def test_sums_and_skips_blanks():
    assert sum_column([{"a": "$1.50"}, {"a": ""}, {"a": "  "}, {"a": "-0.25"}], "a") == 125
    assert sum_column([], "a") == 0


def test_missing_column():
    with pytest.raises(KeyError):
        sum_column([{"a": "1"}, {"b": "1"}], "a")


def test_bad_cell_names_its_row():
    with pytest.raises(ValueError, match=r"row 3\b"):
        sum_column([{"a": "1"}, {"a": ""}, {"a": "x"}], "a")
