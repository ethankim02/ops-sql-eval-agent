# ops-sql-eval-agent

A natural-language-to-SQL agent for operational data, plus an evaluation harness that runs every generated query, checks its answer against a hand-written gold query, and labels what went wrong when it is wrong.

> **Status.** The harness, the 40-question evaluation set, the safety checks, the error taxonomy and the Claude generator are built and tested (33 tests, CI on every push). The reports in `reports/` come from runs that need no API key: a gold-query sanity run and a planted-error check of the taxonomy. **No model accuracy is reported yet.** The Claude run (`make eval-claude`) needs an Anthropic API credential, and its report will be committed once it has been run.

## Why

Operations teams want answers from CSV exports and log tables without writing SQL. An LLM can write the SQL, but a query that runs is not the same as one that gives the right answer: a missing filter or a join on the wrong key returns plausible numbers. This project treats generated SQL as something to be measured. Every query is executed, compared with a gold answer and, when it fails, sorted into an error category, so you can tell *how often* the agent is wrong and *in what way*.

## How it works

```mermaid
flowchart LR
    A[Olist CSVs<br/>SHA-256 pinned] --> B[Loader +<br/>schema inference]
    B --> C[(DuckDB<br/>read-only)]
    Q[Question] --> D[Schema-aware prompt<br/>cached system block]
    B --> D
    D --> E[Claude<br/>JSON answer: sql, assumptions]
    E --> F[Validator<br/>one read-only SELECT]
    F --> C
    C -- error --> R[One repair turn<br/>error sent back]
    R --> E
    subgraph Evaluation
      C --> I[Generated result]
      G[Gold query] --> J[Gold result]
      I --> K[Execution match]
      J --> K
      K -- wrong --> L[Structural diff<br/>error label]
      L --> M[Report]
      K --> M
    end
```

| Step | Module | What it does |
|---|---|---|
| Load | `src/opssql/loader.py` | Downloads 7 Olist tables (about 64 MB), checks each file's SHA-256 and loads them into DuckDB. Zip-code prefixes are kept as text so leading zeros survive. |
| Describe | `loader.infer_schema` | Builds the schema text the model sees. It lists tables, row counts, types and NULL counts, every value of low-cardinality text columns (e.g. `order_status`), and join keys. It also adds short notes on columns whose meaning a dump cannot show. Join keys are *inferred*: an `*_id` column counts as a foreign key only if every value appears in a table where that column is unique. |
| Generate | `src/opssql/agent.py` | Calls `claude-opus-5-5` with adaptive thinking, an explicit effort level and a JSON-schema output (`{sql, assumptions}`). The schema sits in a cached system block, so after the first question it is read from cache. Server-side refusal fallbacks are on, and a refusal is recorded as its own label. |
| Guard | `src/opssql/validate.py`, `execute.py` | Two layers. First, sqlglot must parse exactly one `SELECT`/`WITH`/set-operation statement. DDL, DML, `COPY`/`ATTACH`/`PRAGMA`/`SET`, file-reading table functions and file paths used as table names are all rejected. Second, DuckDB is opened `read_only=True` with `enable_external_access=false`. Queries are interrupted after 20 s and capped at 100,000 rows. |
| Repair | `agent.ClaudeGenerator` | If a query fails validation or execution, the database error goes back to the model once. A *wrong answer* is never sent back, because that would leak the gold answer. Accuracy is reported both before and after this step. |
| Score | `src/opssql/compare.py` | Measures execution accuracy: generated and gold results must contain the same rows. Column names and column order are ignored. Extra columns are allowed if every gold column is present. Row order counts only for questions marked `ordered`. Numbers are compared at 2 decimals. |
| Diagnose | `src/opssql/errors.py` | Labels each failure; see below. |
| Report | `src/opssql/evaluate.py` | Writes `reports/<run>.md` and `reports/runs/<run>.jsonl`. Each report gives accuracy with a Wilson 95% interval, accuracy by difficulty and tag, error counts, and token use and cost. It also lists every failed question with the gold SQL, the generated SQL and the model's stated assumptions. |

## Data

The [Olist Brazilian e-commerce dataset](https://github.com/olist/work-at-olist-data) is real, anonymised order data from 2016–2018, published by Olist under the MIT licence. It is used here because it looks like operational exports: seven related tables with lifecycle timestamps, statuses, payments, reviews and missing values.

| Table | Rows | Notes |
|---|---|---|
| orders | 99,441 | status, purchase/approval/carrier/delivery/estimated timestamps |
| order_items | 112,650 | one row per item: price, freight, seller, product |
| order_payments | 103,886 | several rows when an order is split across payment methods |
| order_reviews | 99,224 | score 1–5, optional comment |
| customers | 99,441 | `customer_id` is per order; `customer_unique_id` is the person |
| sellers | 3,095 | |
| products | 32,951 | category name in Portuguese; 610 without category |

The geolocation table is left out: it is the largest file and no question needs it.

The `customer_id` vs `customer_unique_id` distinction is a deliberate trap. Four questions ask about *people*. Counting per-order ids instead gives an answer that looks plausible but is wrong.

`tests/fixtures/olist_sample/` holds a referentially complete 1.5% sample, made by `scripts/make_fixture.py`. It keeps the orders with ids below `04` and every row they reference. The test suite runs on this sample without downloading anything.

## Evaluation set

`data/eval/questions.yaml` has 40 questions, each with a hand-written gold query.

- By difficulty: 15 easy, 15 medium and 10 hard.
- By tag: aggregation 27, join 13, filter 12, time 10, ranking 9, nested 8, ordering 5, nulls 5, ratio 4, semantics 4, window 1.

The questions spell out the definitions an analyst would otherwise have to guess: rounding, which timestamp, what "late" means, whether to count people or customer ids. A mismatch should then mean the SQL is wrong, not that the model read an ambiguous question differently. Every top-N question was checked for ties at the cut-off, so ordered comparisons are deterministic.

## Error taxonomy

A query that does not run is labelled from the validator or the database error:

| Label | Meaning |
|---|---|
| `parse_error` | not valid DuckDB SQL |
| `unsafe_sql` | not a single read-only SELECT |
| `unknown_identifier` | table or column that does not exist (schema linking) |
| `runtime_error` | failed at run time (types, casts, functions) |
| `timeout`, `too_many_rows` | past 20 s or 100,000 rows |
| `refusal`, `no_sql` | the model declined, or the answer held no query |

A query that runs but gives the wrong answer is diagnosed by comparing its structure with the gold query. The comparison covers base tables, join keys, aggregate functions and grouping, WHERE/HAVING conditions, and ORDER BY/LIMIT. Every differing aspect is recorded. The first in this order becomes the primary label: `wrong_tables`, `wrong_join`, `wrong_aggregation`, `wrong_filter`, `wrong_ordering_limit`. If the structures match, the label is `wrong_columns` (same number of rows) or `other_mismatch`.

### Does the taxonomy name the right error?

The structural diff is a heuristic, so it is tested. `src/opssql/mutations.py` plants one known error in each gold query, 178 mutants in all, and scores each mutant like a model answer. Run `make reports` to produce `reports/taxonomy_validation.md`:

| Operator | Planted error | Mutants | Still correct | Wrong answer or failure | Primary label right | Label anywhere |
|---|---|---|---|---|---|---|
| drop_filter | wrong_filter | 27 | 9 | 18 | 17 (94%) | 18 (100%) |
| change_literal | wrong_filter | 23 | 0 | 23 | 22 (96%) | 22 (96%) |
| swap_aggregate | wrong_aggregation | 20 | 0 | 20 | 20 (100%) | 20 (100%) |
| count_distinct | wrong_aggregation | 5 | 2 | 3 | 3 (100%) | 3 (100%) |
| flip_order | wrong_ordering_limit | 14 | 0 | 14 | 14 (100%) | 14 (100%) |
| change_limit | wrong_ordering_limit | 9 | 0 | 9 | 9 (100%) | 9 (100%) |
| column_typo | unknown_identifier | 29 | 0 | 29 | 29 (100%) | 29 (100%) |
| wrong_join_key | wrong_join | 11 | 0 | 11 | 11 (100%) | 11 (100%) |
| truncate | parse_error | 40 | 0 | 40 | 40 (100%) | 40 (100%) |
| **all** | | 178 | 11 | 167 | 165 (99%) | 166 (99%) |

How to read this:

- **"Still correct"** counts mutants whose change did not alter the answer. For example, dropping `order_delivered_customer_date IS NOT NULL` changes nothing when the other conditions already exclude NULLs. These mutants confirm that the scorer judges answers, not query text.
- **Two mutants were mislabelled.** In one, the dropped filter was a `NOT EXISTS` subquery, so the set of tables changed too and `wrong_tables` came first. In the other, the changed literal sat inside a `CASE` expression, not a WHERE clause.
- **The 99% is an upper bound.** A mutant differs from gold in exactly one place. A real model answer can differ in several places, or be written in a quite different form. Treat the labels on real model errors as a first sort, and check them against the failed queries, which the report lists.

## Results so far

| Run | Execution accuracy | What it shows |
|---|---|---|
| `gold` (`reports/gold.md`) | 40/40 | The harness accepts every gold answer, including ordered and multi-column ones. Any error in a model run comes from the model, not the scorer. |
| planted errors (`reports/taxonomy_validation.md`) | 167 of 178 mutants rejected; 165 labelled as planted | The scorer catches single errors and the taxonomy names them. |
| `claude-opus-5-5-medium` | not run yet | Needs an Anthropic API credential. `make eval-claude` writes `reports/claude-opus-5-5-medium.md`. |

Cost of one Claude run: 40 questions, plus a repair turn for any query that fails to run. The system prompt with the schema is about 1,100 tokens and is cached after the first request. Most of the cost is thinking and output tokens. A run should cost a few dollars at most at list price ($4 / $20 per million input / output tokens), and the report records the actual token use and cost.

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
make install          # pip install -e '.[dev]'
make test             # 33 tests on the committed sample, no download
make reports          # download + checksum Olist, build DuckDB, gold run, taxonomy check
python -m opssql schema                     # the schema text the model sees

# Claude run: needs credentials (ant auth login, or set ANTHROPIC_API_KEY)
make eval-claude                            # = python -m opssql eval --generator claude --effort medium
python -m opssql eval --generator claude --effort high --name opus-high
python -m opssql eval --generator replay:reports/runs/opus-high.jsonl   # re-score a saved run, no API calls
```

CI runs ruff and the tests. It then rebuilds the full database and checks that the committed reports are reproduced exactly.

## Repository layout

```
data/eval/questions.yaml      40 questions + gold SQL
src/opssql/
  loader.py                   download, checksum, DuckDB load, schema inference
  agent.py                    Claude generator (+ gold and replay generators)
  validate.py                 read-only SQL checks (sqlglot)
  execute.py                  read-only DuckDB execution with timeout
  compare.py                  execution-accuracy comparison
  errors.py                   error taxonomy and structural diagnosis
  mutations.py                planted-error validation of the taxonomy
  evaluate.py                 scoring loop, run files, markdown report
  __main__.py                 CLI: build | schema | eval | taxonomy
scripts/make_fixture.py       cuts the test sample
tests/                        33 tests; fixtures/olist_sample is the 1.5% sample
reports/                      generated reports and run files
```

## Limitations

- **Size.** Forty questions give wide confidence intervals: 32/40 has a 95% interval of 65–90%. The set is for finding error patterns and comparing settings on the same questions, not for a leaderboard number.
- **Who wrote the questions.** The same author wrote the questions and the gold queries, after seeing the data. Real users ask vaguer questions. This set measures SQL correctness under clear specifications, not how the agent handles ambiguity.
- **Comparison tolerance.** Numbers are compared at 2 decimals, so an error in the third decimal passes. A question that needs more precision should say so.
- **Diagnosis of real errors.** The labels on wrong answers come from a structural heuristic. It is checked only against single planted errors; real errors need the per-question listing in the report.

## Tech stack

Python · DuckDB · sqlglot · Anthropic Python SDK (Claude Opus 5.5, structured outputs, prompt caching) · pytest · GitHub Actions

## Licence

Code: MIT ([LICENSE](LICENSE)). Data: the Olist public dataset, MIT, credited above; `tests/fixtures/olist_sample/NOTICE` covers the committed sample.
