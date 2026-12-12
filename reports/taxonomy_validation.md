# Error-taxonomy validation (planted errors)

Each gold query is mutated with one known error; the mutant is scored like a model answer.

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

## Confusion (rows: planted, columns: primary label assigned)

| planted \ assigned | parse_error | unknown_identifier | wrong_aggregation | wrong_columns | wrong_filter | wrong_join | wrong_ordering_limit | wrong_tables |
|---|---|---|---|---|---|---|---|---|
| parse_error | 40 |  |  |  |  |  |  |  |
| unknown_identifier |  | 29 |  |  |  |  |  |  |
| wrong_aggregation |  |  | 23 |  |  |  |  |  |
| wrong_filter |  |  |  | 1 | 39 |  |  | 1 |
| wrong_join |  |  |  |  |  | 11 |  |  |
| wrong_ordering_limit |  |  |  |  |  |  | 23 |  |

## Mislabelled mutants

- q23 `drop_filter` → wrong_tables, wrong_filter: `SELECT COUNT(*) FROM orders AS o`
- q36 `change_literal` → wrong_columns: `SELECT ROUND(100.0 * AVG(CASE WHEN n > 2 THEN 1 ELSE 0 END), 2) FROM (SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS n FROM customers AS c JOIN orders AS o ON o.customer_id = c.customer_id GROUP BY 1)`
