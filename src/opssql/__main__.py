"""Command line: python -m opssql {build,schema,eval,taxonomy}"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import evaluate, execute, loader, mutations

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
DB = ROOT / "data" / "olist.duckdb"
REPORTS = ROOT / "reports"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="opssql")
    ap.add_argument("--db", type=Path, default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="download the Olist CSVs (SHA-256 checked) and build the DuckDB file")
    b.add_argument("--raw", type=Path, default=RAW)
    sub.add_parser("schema", help="print the schema text given to the model")
    e = sub.add_parser("eval", help="score a generator on the evaluation set")
    e.add_argument("--generator", default="gold", help="gold | claude | replay:<run.jsonl>")
    e.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    e.add_argument("--repairs", type=int, default=1)
    e.add_argument("--only", nargs="*", help="question ids to run")
    e.add_argument("--name", help="report name (default: generator name)")
    e.add_argument("--out", type=Path, default=REPORTS)
    t = sub.add_parser("taxonomy", help="validate the error taxonomy with planted errors")
    t.add_argument("--out", type=Path, default=REPORTS)
    args = ap.parse_args(argv)

    if args.cmd == "build":
        loader.download(args.raw)
        loader.build_db(args.raw, args.db)
        print(f"built {args.db}")
        return
    con = execute.connect(args.db)
    if args.cmd == "schema":
        print(loader.infer_schema(con).render())
        return
    questions = evaluate.load_questions()
    scorer = evaluate.Scorer(con)
    if args.cmd == "taxonomy":
        res = mutations.evaluate_taxonomy(questions, scorer)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "taxonomy_validation.md").write_text(mutations.taxonomy_report(res))
        (args.out / "taxonomy_validation.json").write_text(
            json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2, sort_keys=True) + "\n"
        )
        print(f"wrote {args.out / 'taxonomy_validation.md'}")
        return
    if args.only:
        questions = [q for q in questions if q["id"] in set(args.only)]
    from .agent import ClaudeGenerator, GoldGenerator, ReplayGenerator

    if args.generator == "gold":
        gen = GoldGenerator()
    elif args.generator == "claude":
        gen = ClaudeGenerator(loader.infer_schema(con).render(), effort=args.effort, max_repairs=args.repairs)
    elif args.generator.startswith("replay:"):
        gen = ReplayGenerator(Path(args.generator.split(":", 1)[1]))
    else:
        ap.error(f"unknown generator {args.generator}")
    name = args.name or gen.name
    records = evaluate.run(gen, questions, scorer)
    if not args.generator.startswith("replay:"):
        evaluate.save_run(records, args.out / "runs" / f"{name}.jsonl")
    (args.out / f"{name}.md").write_text(evaluate.report(name, records))
    s = evaluate.summarize(records)
    print(f"{name}: {s['correct_final']}/{s['n']} correct (first attempt {s['correct_first']}), cost ${s['cost_usd']:.2f}")


if __name__ == "__main__":
    main()
