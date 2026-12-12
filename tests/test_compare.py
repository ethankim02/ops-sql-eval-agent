import datetime as dt

from opssql.compare import results_match


def test_column_names_order_and_extra_columns_are_ignored():
    gold = [(1, "a"), (2, "b")]
    assert results_match(gold, ["x", "y"], [("b", 2, 0), ("a", 1, 0)], ["p", "q", "r"], ordered=False)


def test_order_matters_only_when_gold_is_ordered():
    gold = [(1, "a"), (2, "b")]
    gen = [(2, "b"), (1, "a")]
    assert results_match(gold, ["x", "y"], gen, ["x", "y"], ordered=False)
    assert not results_match(gold, ["x", "y"], gen, ["x", "y"], ordered=True)


def test_rows_must_pair_up_not_just_columns():
    assert not results_match([(1, "a"), (2, "b")], ["x", "y"], [(1, "b"), (2, "a")], ["x", "y"], ordered=False)


def test_missing_gold_column_or_row_fails():
    assert not results_match([(1, "a")], ["x", "y"], [(1,)], ["x"], ordered=False)
    assert not results_match([(1,), (2,)], ["x"], [(1,)], ["x"], ordered=False)


def test_floats_compared_to_cents_and_types_normalised():
    assert results_match([(10.004,)], ["x"], [(10.0,)], ["y"], ordered=False)
    assert not results_match([(10.02,)], ["x"], [(10.0,)], ["y"], ordered=False)
    assert results_match([(3,)], ["x"], [(3.0,)], ["y"], ordered=False)
    ts = dt.datetime(2018, 1, 2, 3, 4, 5)
    assert results_match([(ts,)], ["x"], [(ts,)], ["y"], ordered=False)


def test_duplicate_rows_count():
    assert not results_match([(1,), (1,)], ["x"], [(1,), (2,)], ["x"], ordered=False)
