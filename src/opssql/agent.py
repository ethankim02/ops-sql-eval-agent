"""Text-to-SQL generators.

`ClaudeGenerator` asks Claude for one DuckDB query per question, with the schema
in a cached system prompt and the answer constrained to a JSON object. If the
query fails validation or execution, the error is sent back once so the model
can repair it ("self-repair"); the evaluation reports accuracy with and without
that step.

`GoldGenerator` and `ReplayGenerator` need no API key: the first returns the
gold query (a harness sanity check that must score 100%), the second replays a
saved run so a report can be rebuilt without calling the model again.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Opus 5.5 list prices, USD per million tokens (cache writes 1.25x input, reads $0.20).
PRICE = {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20}

SYSTEM_TEMPLATE = """You translate questions about an e-commerce operations database into a single DuckDB SQL query.

Rules:
- Return exactly one read-only query (SELECT or WITH ... SELECT). No DDL, DML, PRAGMA, file or network functions.
- Use only the tables and columns listed in the schema below; quote nothing that does not need quoting.
- Return only the columns the question asks for, in the order it names them.
- Follow the question's definitions exactly (rounding, which timestamp, how a ratio is formed).
- When the question leaves a choice open, pick the most common analyst reading and state it in `assumptions`.
- Add ORDER BY only when the question asks for an order or a top-N.

Schema:
{schema}
"""

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string", "description": "one DuckDB query"},
        "assumptions": {"type": "string", "description": "readings chosen where the question was open; empty if none"},
    },
    "required": ["sql", "assumptions"],
    "additionalProperties": False,
}


@dataclass
class Attempt:
    sql: str | None
    assumptions: str = ""
    stop_reason: str | None = None
    model: str | None = None
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0
    error: str | None = None  # API or parsing failure, not a SQL error


@dataclass
class Generation:
    attempts: list[Attempt]

    @property
    def first(self) -> Attempt:
        return self.attempts[0]

    @property
    def final(self) -> Attempt:
        return self.attempts[-1]


class GoldGenerator:
    name = "gold"

    def generate(self, question: dict, check) -> Generation:
        return Generation([Attempt(sql=question["gold"], model="gold")])


class ReplayGenerator:
    """Replays the attempts saved in a run file (reports/runs/<name>.jsonl)."""

    def __init__(self, path: Path):
        self.name = Path(path).stem
        self.saved = {}
        for line in Path(path).read_text().splitlines():
            rec = json.loads(line)
            self.saved[rec["id"]] = [Attempt(**a) for a in rec["attempts"]]

    def generate(self, question: dict, check) -> Generation:
        return Generation(self.saved[question["id"]])


def cost_usd(usage: dict) -> float:
    return (
        usage.get("input_tokens", 0) * PRICE["input"]
        + usage.get("output_tokens", 0) * PRICE["output"]
        + usage.get("cache_creation_input_tokens", 0) * PRICE["cache_write"]
        + usage.get("cache_read_input_tokens", 0) * PRICE["cache_read"]
    ) / 1e6


class ClaudeGenerator:
    def __init__(self, schema_text: str, effort: str = "medium", max_repairs: int = 1, model: str = MODEL, client=None):
        import anthropic

        self.anthropic = anthropic
        self.client = client or anthropic.Anthropic(max_retries=4)
        self.model = model
        self.effort = effort
        self.max_repairs = max_repairs
        self.name = f"{model}-{effort}"
        # Stable prefix: identical bytes on every request so the schema is read from cache.
        self.system = [{"type": "text", "text": SYSTEM_TEMPLATE.format(schema=schema_text), "cache_control": {"type": "ephemeral"}}]

    def _call(self, messages: list) -> tuple[Attempt, list]:
        t0 = time.perf_counter()
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=self.system,
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except self.anthropic.APIStatusError as e:
            return Attempt(sql=None, error=f"{type(e).__name__}: {e.status_code}", seconds=time.perf_counter() - t0), []
        except self.anthropic.APIConnectionError as e:
            return Attempt(sql=None, error=f"connection: {e}", seconds=time.perf_counter() - t0), []
        seconds = time.perf_counter() - t0
        u = resp.usage
        usage = {
            k: getattr(u, k, 0) or 0 for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        }
        att = Attempt(sql=None, stop_reason=resp.stop_reason, model=resp.model, usage=usage, seconds=seconds)
        if resp.stop_reason == "refusal":
            return att, resp.content
        text = "".join(b.text for b in resp.content if b.type == "text")
        try:
            data = json.loads(text)
            att.sql, att.assumptions = data["sql"], data.get("assumptions", "")
        except (json.JSONDecodeError, KeyError, TypeError):
            att.error = f"unparseable answer (stop_reason={resp.stop_reason})"
        return att, resp.content

    def generate(self, question: dict, check) -> Generation:
        """`check(sql)` returns an error message, or None if the query validated and ran."""
        messages = [{"role": "user", "content": question["question"]}]
        attempts = []
        for i in range(1 + self.max_repairs):
            att, content = self._call(messages)
            attempts.append(att)
            if att.sql is None:
                break
            problem = check(att.sql)
            if problem is None or i == self.max_repairs:
                break
            # Keep the full assistant turn (thinking blocks included) and report the error.
            messages += [
                {"role": "assistant", "content": content},
                {"role": "user", "content": f"That query failed: {problem}\nReturn a corrected query."},
            ]
        return Generation(attempts)
