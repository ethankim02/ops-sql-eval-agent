"""Score a generator on the evaluation set and write a run file and a report."""

from __future__ import annotations

import dataclasses
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from . import compare, errors, execute
from .agent import cost_usd
from .validate import ValidationError, validate

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "data" / "eval" / "questions.yaml"


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    return yaml.safe_load(Path(path).read_text())


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


class Scorer:
    def __init__(self, con, timeout_s: float = 20.0):
        self.con = con
        self.timeout_s = timeout_s
        self._gold_cache = {}

    def gold(self, q: dict):
        if q["id"] not in self._gold_cache:
            tree = validate(q["gold"])
            res = execute.run(self.con, q["gold"], self.timeout_s)
            if not res.ok:
                raise RuntimeError(f"gold query {q['id']} failed: {res.error}")
            self._gold_cache[q["id"]] = (tree, res)
        return self._gold_cache[q["id"]]

    def check(self, sql: str) -> str | None:
        """Error text for a query that fails validation or execution, else None."""
        try:
            validate(sql)
        except ValidationError as e:
            return f"{e.kind}: {e}"
        res = execute.run(self.con, sql, self.timeout_s)
        return None if res.ok else f"{res.error_kind}: {res.error}"

    def score(self, q: dict, sql: str | None, stop_reason: str | None = None) -> dict:
        """Return {"correct": bool, "labels": [...], "detail": str}."""
        if stop_reason == "refusal":
            return {"correct": False, "labels": ["refusal"], "detail": ""}
        if not sql:
            return {"correct": False, "labels": ["no_sql"], "detail": ""}
        try:
            tree = validate(sql)
        except ValidationError as e:
            return {"correct": False, "labels": [e.kind], "detail": str(e)}
        res = execute.run(self.con, sql, self.timeout_s)
        if not res.ok:
            return {"correct": False, "labels": [res.error_kind], "detail": res.error}
        gtree, gres = self.gold(q)
        if compare.results_match(gres.rows, gres.columns, res.rows, res.columns, q.get("ordered", False)):
            return {"correct": True, "labels": [], "detail": ""}
        labels = errors.diagnose_mismatch(gtree, tree, len(gres.rows) == len(res.rows))
        detail = f"gold {len(gres.rows)} rows, generated {len(res.rows)} rows"
        return {"correct": False, "labels": labels, "detail": detail}


def run(generator, questions: list[dict], scorer: Scorer, progress=print) -> list[dict]:
    records = []
    for q in questions:
        gen = generator.generate(q, scorer.check)
        first = scorer.score(q, gen.first.sql, gen.first.stop_reason)
        final = first if len(gen.attempts) == 1 else scorer.score(q, gen.final.sql, gen.final.stop_reason)
        rec = {
            "id": q["id"],
            "question": q["question"],
            "tags": q.get("tags", []),
            "difficulty": q.get("difficulty"),
            "gold": q["gold"].strip(),
            "attempts": [dataclasses.asdict(a) for a in gen.attempts],
            "first": first,
            "final": final,
        }
        records.append(rec)
        if progress:
            mark = "ok " if final["correct"] else "BAD"
            progress(f"{q['id']} {mark} {','.join(final['labels'])}")
    return records


def save_run(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, default=str) + "\n" for r in records))


def summarize(records: list[dict]) -> dict:
    n = len(records)
    k_first = sum(r["first"]["correct"] for r in records)
    k_final = sum(r["final"]["correct"] for r in records)
    usage = Counter()
    for r in records:
        for a in r["attempts"]:
            usage.update(a.get("usage") or {})
    by = defaultdict(lambda: [0, 0])
    for r in records:
        for key in [f"difficulty:{r['difficulty']}"] + [f"tag:{t}" for t in r["tags"]]:
            by[key][0] += r["final"]["correct"]
            by[key][1] += 1
    primary = Counter(r["final"]["labels"][0] for r in records if not r["final"]["correct"])
    any_label = Counter(lbl for r in records if not r["final"]["correct"] for lbl in r["final"]["labels"])
    return {
        "n": n,
        "correct_first": k_first,
        "correct_final": k_final,
        "ci_final": wilson(k_final, n),
        "repairs": sum(len(r["attempts"]) > 1 for r in records),
        "usage": dict(usage),
        "cost_usd": cost_usd(usage),
        "by": {k: tuple(v) for k, v in sorted(by.items())},
        "primary_labels": dict(primary),
        "all_labels": dict(any_label),
        "models": sorted({a.get("model") for r in records for a in r["attempts"] if a.get("model")}),
    }


def report(name: str, records: list[dict]) -> str:
    s = summarize(records)
    lo, hi = s["ci_final"]
    lines = [
        f"# Evaluation report: {name}",
        "",
        f"Questions: {s['n']}  ·  models that answered: {', '.join(s['models']) or '-'}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Execution accuracy, first attempt | {s['correct_first']}/{s['n']} ({s['correct_first'] / s['n']:.1%}) |",
        f"| Execution accuracy, after self-repair | {s['correct_final']}/{s['n']} ({s['correct_final'] / s['n']:.1%}), "
        f"95% CI {lo:.1%}–{hi:.1%} |",
        f"| Questions that used a repair turn | {s['repairs']} |",
    ]
    if s["usage"]:
        u = s["usage"]
        lines.append(
            f"| Tokens (input / cache write / cache read / output) | {u.get('input_tokens', 0):,} / "
            f"{u.get('cache_creation_input_tokens', 0):,} / {u.get('cache_read_input_tokens', 0):,} / "
            f"{u.get('output_tokens', 0):,} |"
        )
        lines.append(f"| Cost at list price | ${s['cost_usd']:.2f} |")
    lines += ["", "## Accuracy by difficulty and tag", "", "| Slice | Correct | n |", "|---|---|---|"]
    for key, (k, n) in s["by"].items():
        lines.append(f"| {key} | {k} | {n} |")
    lines += ["", "## Errors (after self-repair)", ""]
    if not s["all_labels"]:
        lines.append("None.")
    else:
        lines += ["| Label | Meaning | Primary | Any |", "|---|---|---|---|"]
    for lbl in errors.ALL_LABELS:
        if s["all_labels"].get(lbl):  # empty when there were no failures
            lines.append(f"| {lbl} | {errors.DESCRIPTIONS[lbl]} | {s['primary_labels'].get(lbl, 0)} | {s['all_labels'][lbl]} |")
    bad = [r for r in records if not r["final"]["correct"]]
    if bad:
        lines += ["", "## Failed questions", ""]
        for r in bad:
            a = r["attempts"][-1]
            lines += [
                f"### {r['id']}: {', '.join(r['final']['labels'])}",
                "",
                r["question"],
                "",
                "Gold:",
                "```sql",
                r["gold"],
                "```",
                "Generated:",
                "```sql",
                (a.get("sql") or "").strip(),
                "```",
            ]
            if a.get("assumptions"):
                lines += [f"Model's stated assumptions: {a['assumptions']}"]
            if r["final"]["detail"]:
                lines += [f"Detail: {r['final']['detail']}"]
            lines.append("")
    return "\n".join(lines) + "\n"
