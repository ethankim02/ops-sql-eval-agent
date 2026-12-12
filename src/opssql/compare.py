"""Execution accuracy: do two result sets hold the same answer?

Column names and column order are ignored, and extra columns in the generated
result are allowed as long as every gold column is present. Rows are compared as
a multiset unless the gold query orders its output. Floats are compared after
rounding to 2 decimals, so a model that rounds money to cents is not penalised.
"""

from __future__ import annotations

import datetime as dt
import decimal
import itertools
from collections import Counter

FLOAT_DECIMALS = 2
MAX_MAPPINGS = 5000


def norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float, decimal.Decimal)):
        f = round(float(v), FLOAT_DECIMALS)
        return 0.0 if f == 0 else f  # fold -0.0
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return round(v.total_seconds(), FLOAT_DECIMALS)
    return str(v)


def _columns(rows, n):
    return [[norm(r[i]) for r in rows] for i in range(n)]


def results_match(gold_rows, gold_cols, gen_rows, gen_cols, ordered: bool) -> bool:
    if len(gold_rows) != len(gen_rows):
        return False
    if not gold_rows:
        return True  # both empty: nothing to disagree on
    g = _columns(gold_rows, len(gold_cols))
    p = _columns(gen_rows, len(gen_cols))
    key = (lambda col: col) if ordered else (lambda col: sorted(col, key=repr))
    pkeys = [key(c) for c in p]
    candidates = []
    for gc in g:
        k = key(gc)
        match = [j for j, pk in enumerate(pkeys) if pk == k]
        if not match:
            return False
        candidates.append(match)
    gold_set = list(zip(*g, strict=True))
    target = gold_set if ordered else Counter(gold_set)
    for n, mapping in enumerate(itertools.product(*candidates)):
        if n >= MAX_MAPPINGS:
            break
        if len(set(mapping)) != len(mapping):
            continue
        proj = list(zip(*(p[j] for j in mapping), strict=True))
        if (proj if ordered else Counter(proj)) == target:
            return True
    return False
