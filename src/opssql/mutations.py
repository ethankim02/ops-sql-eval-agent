"""Validate the error taxonomy by planting known errors in gold queries.

Each operator makes one kind of mistake a text-to-SQL model makes (drop a filter,
use the wrong aggregate, join on the wrong key, ...). Every mutant is scored like
a model answer; when it returns a wrong answer or fails, the label the taxonomy
assigns is compared with the error that was planted. Mutants that still return
the gold answer are counted separately (the change happened not to matter).
"""

from __future__ import annotations

from collections import Counter, defaultdict

from sqlglot import exp

from .validate import DIALECT, validate

AGG_SWAP = {"avg": exp.Sum, "sum": exp.Avg, "median": exp.Avg, "max": exp.Min, "min": exp.Max}
# Text literals we can swap for another real value of the same column.
VALUE_SWAP = {
    "canceled": "delivered",
    "delivered": "shipped",
    "boleto": "voucher",
    "credit_card": "debit_card",
    "SP": "RJ",
    "beleza_saude": "esporte_lazer",
    "not_defined": "voucher",
}
# Wrong-but-plausible column names, as a model might guess them.
COLUMN_TYPO = {
    "customer_state": "state",
    "order_purchase_timestamp": "order_date",
    "payment_value": "amount",
    "review_score": "score",
    "price": "item_price",
    "product_category_name": "category",
    "seller_state": "state",
    "order_status": "status",
    "freight_value": "freight",
}
# Other *_id columns that exist in a table (for wrong-key joins).
OTHER_KEYS = {
    "customers": "customer_unique_id",
    "order_items": "seller_id",
    "orders": "customer_id",
    "products": "product_id",
    "sellers": "seller_id",
    "order_payments": "order_id",
    "order_reviews": "review_id",
}

EXPECTED = {
    "drop_filter": "wrong_filter",
    "change_literal": "wrong_filter",
    "swap_aggregate": "wrong_aggregation",
    "count_distinct": "wrong_aggregation",
    "flip_order": "wrong_ordering_limit",
    "change_limit": "wrong_ordering_limit",
    "column_typo": "unknown_identifier",
    "wrong_join_key": "wrong_join",
    "truncate": "parse_error",
}


def _conj_list(cond):
    if isinstance(cond, exp.And):
        return _conj_list(cond.left) + _conj_list(cond.right)
    return [cond]


def _sites(tree, cls):
    return [n for n in tree.find_all(cls)]


def mutants(gold_sql: str):
    """Yield (operator, mutated_sql) pairs; at most one mutant per operator and site."""
    tree = validate(gold_sql)

    def emit(op, t):
        return op, t.sql(dialect=DIALECT)

    for i, where in enumerate(_sites(tree, exp.Where)):
        parts = [
            c
            for c in _conj_list(where.this)
            if not (isinstance(c, exp.EQ) and isinstance(c.left, exp.Column) and isinstance(c.right, exp.Column))
        ]
        for j in range(len(parts)):
            t = tree.copy()
            w = _sites(t, exp.Where)[i]
            keep = [
                c
                for c in _conj_list(w.this)
                if not (isinstance(c, exp.EQ) and isinstance(c.left, exp.Column) and isinstance(c.right, exp.Column))
            ]
            target = keep[j]
            rest = [c for c in _conj_list(w.this) if c is not target]
            if rest:
                w.set("this", exp.and_(*rest))
            else:
                w.pop()
            yield emit("drop_filter", t)

    for k, lit in enumerate(_sites(tree, exp.Literal)):
        parent = lit.parent
        if not isinstance(parent, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In)):
            continue
        if lit.is_string and lit.this in VALUE_SWAP:
            new = exp.Literal.string(VALUE_SWAP[lit.this])
        elif lit.is_number:
            new = exp.Literal.number(int(float(lit.this)) + 1)
        else:
            continue
        t = tree.copy()
        _sites(t, exp.Literal)[k].replace(new)
        yield emit("change_literal", t)

    for k in range(len(_sites(tree, exp.AggFunc))):
        t = tree.copy()
        node = _sites(t, exp.AggFunc)[k]
        if node.key in AGG_SWAP and node.this is not None:
            node.replace(AGG_SWAP[node.key](this=node.this.copy()))
            yield emit("swap_aggregate", t)
        elif isinstance(node, exp.Count) and isinstance(node.this, exp.Distinct):
            node.set("this", node.this.expressions[0].copy())
            yield emit("count_distinct", t)

    if _sites(tree, exp.Ordered):  # the leading sort key is enough
        t = tree.copy()
        node = _sites(t, exp.Ordered)[0]
        node.set("desc", not node.args.get("desc"))
        yield emit("flip_order", t)

    lim = tree.args.get("limit")
    if lim is not None and isinstance(lim.expression, exp.Literal):
        t = tree.copy()
        t.args["limit"].set("expression", exp.Literal.number(int(lim.expression.this) + 2))
        yield emit("change_limit", t)

    for k, col in enumerate(_sites(tree, exp.Column)):
        if col.name in COLUMN_TYPO:
            t = tree.copy()
            c = _sites(t, exp.Column)[k]
            c.set("this", exp.to_identifier(COLUMN_TYPO[col.name]))
            yield emit("column_typo", t)
            break

    aliases = {t.alias_or_name: t.name for t in tree.find_all(exp.Table)}
    for k, j in enumerate(_sites(tree, exp.Join)):
        on = j.args.get("on")
        if not (isinstance(on, exp.EQ) and isinstance(on.left, exp.Column)):
            continue
        table = aliases.get(on.left.table)
        other = OTHER_KEYS.get(table)
        if other and other != on.left.name:
            t = tree.copy()
            left = _sites(t, exp.Join)[k].args["on"].left
            left.set("this", exp.to_identifier(other))
            yield emit("wrong_join_key", t)

    text = gold_sql.strip()
    yield "truncate", text[: max(8, int(len(text) * 0.6))] + " ("


def evaluate_taxonomy(questions, scorer) -> dict:
    rows = []
    for q in questions:
        for op, sql in mutants(q["gold"]):
            res = scorer.score(q, sql)
            rows.append(
                {"id": q["id"], "operator": op, "expected": EXPECTED[op], "sql": sql, "correct": res["correct"], "labels": res["labels"]}
            )
    detected = [r for r in rows if not r["correct"]]
    confusion = defaultdict(Counter)
    for r in detected:
        confusion[r["expected"]][r["labels"][0]] += 1
    per_op = defaultdict(lambda: {"mutants": 0, "still_correct": 0, "primary_hit": 0, "any_hit": 0})
    for r in rows:
        s = per_op[r["operator"]]
        s["mutants"] += 1
        if r["correct"]:
            s["still_correct"] += 1
        else:
            s["primary_hit"] += r["labels"][0] == r["expected"]
            s["any_hit"] += r["expected"] in r["labels"]
    return {"rows": rows, "confusion": {k: dict(v) for k, v in confusion.items()}, "per_operator": dict(per_op)}


def taxonomy_report(result: dict) -> str:
    per = result["per_operator"]
    tot = Counter()
    lines = [
        "# Error-taxonomy validation (planted errors)",
        "",
        "Each gold query is mutated with one known error; the mutant is scored like a model answer.",
        "",
        "| Operator | Planted error | Mutants | Still correct | Wrong answer or failure | Primary label right | Label anywhere |",
        "|---|---|---|---|---|---|---|",
    ]
    for op in EXPECTED:
        if op not in per:
            continue
        s = per[op]
        det = s["mutants"] - s["still_correct"]
        tot.update(s)
        lines.append(
            f"| {op} | {EXPECTED[op]} | {s['mutants']} | {s['still_correct']} | {det} | "
            f"{s['primary_hit']} ({s['primary_hit'] / det:.0%}) | {s['any_hit']} ({s['any_hit'] / det:.0%}) |"
            if det
            else f"| {op} | {EXPECTED[op]} | {s['mutants']} | {s['still_correct']} | 0 | - | - |"
        )
    det = tot["mutants"] - tot["still_correct"]
    lines.append(
        f"| **all** | | {tot['mutants']} | {tot['still_correct']} | {det} | "
        f"{tot['primary_hit']} ({tot['primary_hit'] / det:.0%}) | {tot['any_hit']} ({tot['any_hit'] / det:.0%}) |"
    )
    labels = sorted({lbl for v in result["confusion"].values() for lbl in v})
    lines += [
        "",
        "## Confusion (rows: planted, columns: primary label assigned)",
        "",
        "| planted \\ assigned | " + " | ".join(labels) + " |",
        "|---" * (len(labels) + 1) + "|",
    ]
    for exp_lbl, cnt in sorted(result["confusion"].items()):
        lines.append(f"| {exp_lbl} | " + " | ".join(str(cnt.get(lbl, "")) for lbl in labels) + " |")
    misses = [r for r in result["rows"] if not r["correct"] and r["labels"][0] != r["expected"]]
    if misses:
        lines += ["", "## Mislabelled mutants", ""]
        for r in misses:
            lines.append(f"- {r['id']} `{r['operator']}` → {', '.join(r['labels'])}: `{r['sql']}`")
    return "\n".join(lines) + "\n"
