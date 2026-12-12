# ops-sql-eval-agent

> **Status: active build / project specification.** This repository currently contains the project design only. No implementation or results have been published yet; nothing below reports measured outcomes (no accuracy or benchmark numbers).

A natural-language-to-SQL agent with an automated accuracy and error evaluation pipeline for operational logs and CSVs.

## Problem Statement

Operations, business, and field teams often need answers from CSV exports and log tables but cannot write SQL. LLM-based text-to-SQL tools can generate queries, but without systematic evaluation it is hard to know when an answer is correct, when it silently returns the wrong rows, and why it failed.

## Motivation

Making generated SQL trustworthy requires evaluation, not just generation. This project pairs a text-to-SQL agent with an automated evaluation harness that executes generated queries against a reference database, compares results with gold queries, and categorizes errors — so the system can be measured and improved rather than taken on faith.

## System Design / Architecture

```mermaid
flowchart LR
    A[Operational CSV / logs] --> B[Loader<br/>schema inference]
    B --> C[(DuckDB<br/>tables)]
    Q[Natural-language question] --> D[Schema-aware<br/>prompt builder]
    C --> D
    D --> E[LLM<br/>SQL generation]
    E --> F[SQL validation<br/>parse / read-only check]
    F --> C
    C --> G[Query result]
    subgraph Evaluation
      H[Eval set:<br/>questions + gold SQL] --> I[Run gold & generated SQL]
      I --> J[Result comparison<br/>execution accuracy]
      J --> K[Error taxonomy<br/>syntax, schema, join,<br/>filter, aggregation]
      K --> L[Eval report]
    end
    F --> I
```

## Methodology

1. **Load data**: ingest operational CSVs/logs into DuckDB and infer a schema description used as model context.
2. **Generate SQL**: build a schema-aware prompt from the question and schema; have the LLM produce a single SQL query.
3. **Guard execution**: parse and validate generated SQL, allow read-only queries only, and execute against DuckDB.
4. **Build an evaluation set**: a set of natural-language questions with hand-written gold SQL queries over the same data.
5. **Score**: execute generated and gold queries and compare result sets (execution accuracy), alongside exact/structural checks where useful.
6. **Diagnose errors**: classify failures (syntax errors, unknown columns/tables, wrong joins, wrong filters, wrong aggregation/grouping) and summarize them in an evaluation report.

Evaluation metrics will be computed from actual runs once implemented; no scores are claimed here.

## Data Sources

- Operational-style CSV/log datasets (public datasets or clearly labeled synthetic operational data), documented in the repository once selected.
- The evaluation question set and gold SQL queries will be written and versioned in the repository.

## Planned Repository Structure

```
ops-sql-eval-agent/
├── README.md
├── data/
│   ├── raw/
│   └── eval/           # questions + gold SQL
├── src/
│   ├── loader.py       # CSV/log ingestion & schema inference
│   ├── agent.py        # prompt building & SQL generation
│   ├── validate.py     # SQL parsing & read-only checks
│   ├── execute.py      # DuckDB execution
│   ├── evaluate.py     # execution accuracy & comparisons
│   └── errors.py       # error taxonomy
├── reports/            # generated eval reports
├── tests/
└── requirements.txt
```

## Repository Roadmap

- [ ] Select and document operational dataset
- [ ] Loader and schema inference
- [ ] Text-to-SQL generation with schema context
- [ ] SQL validation and safe execution
- [ ] Evaluation set with gold queries
- [ ] Automated scoring and error categorization
- [ ] Evaluation report output
- [ ] Tests and reproducible run instructions

## Tech Stack

Python · SQL · DuckDB · Pandas · LLM API · SQL parsing · LLM evaluation · Git
