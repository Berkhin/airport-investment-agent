"""Offline model price/quality benchmark.

Runs six deterministic evaluation cases through the *real* :class:`Orchestrator`
and scores each configured model objectively on tool accuracy, numeric
grounding, memo compliance, latency, token usage and estimated cost.

Usage (from the ``backend/`` directory)::

    python -m evals.benchmark --models gemini-4-hydrogen,gemini-3.8-flash

The script is intentionally **not** collected by pytest (it lives outside
``tests/`` and requires live API keys). It prints a Markdown comparison table to
stdout and writes it to ``backend/evals/last_benchmark.md``.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Make ``app`` importable regardless of how the module is invoked.
_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.agent.llm_client import (  # noqa: E402
    AnthropicClient,
    GoogleGenAIClient,
    LLMClient,
    MockLLMClient,
    OpenAIClient,
)
from app.agent.memory import Session  # noqa: E402
from app.agent.orchestrator import Orchestrator  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.data.seed_data import seed  # noqa: E402

# ---------------------------------------------------------------------------
# Evaluation cases
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Case:
    id: str
    question: str
    expected_tool: str
    expected_card: str
    session_key: str


CASES: list[Case] = [
    Case(
        "Q1",
        "Rank the New England airports by investment attractiveness (AIAI).",
        "rank_airports_by_region",
        "ranking_table",
        "q1",
    ),
    Case(
        "Q1-followup",
        "Recalculate New England with double weight on congestion",
        "rank_airports_by_region",
        "ranking_table",
        "q1",
    ),
    Case(
        "Q2",
        "Compare LA and Santa Ana airport congestion levels",
        "compare_airports",
        "comparison_matrix",
        "q2",
    ),
    Case(
        "Q3",
        "What is the percentage of long haul flights out of Anchorage airport?",
        "analyze_long_haul_share",
        "long_haul_breakdown",
        "q3",
    ),
    Case(
        "Q4",
        "What is the unmet flight demand in SFO airport and why?",
        "estimate_unmet_demand",
        "unmet_demand_proxy",
        "q4",
    ),
    Case(
        "Q5",
        "What is the current live FAA status for BOS and SFO?",
        "get_live_airport_status",
        "live_status",
        "q5",
    ),
]

REQUIRED_SECTIONS = [
    "## Direct Takeaway",
    "## Key Metrics & Evidence",
    "## Bottleneck Diagnosis",
    "## Assumptions, Scope & Uncertainty",
]
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)
_LATEX_RE = re.compile(r"\\[a-zA-Z]+")


def memo_compliant(answer: str) -> bool:
    """All four sections present, no raw markdown tables, no LaTeX."""
    if not all(section in answer for section in REQUIRED_SECTIONS):
        return False
    if _TABLE_ROW_RE.search(answer):
        return False
    if _LATEX_RE.search(answer):
        return False
    return True


def _build_client(model_id: str) -> LLMClient:
    """Resolve a model id to a provider client (raises if the key is missing)."""
    settings = get_settings()
    lower = model_id.lower()
    if lower == "mock":
        return MockLLMClient()
    if lower.startswith(("gemini", "google")):
        if not settings.google_api_key:
            raise RuntimeError("GOOGLE_API_KEY is not set")
        return GoogleGenAIClient(model=model_id)
    if lower.startswith(("gpt", "o1", "o3", "o4")):
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        return OpenAIClient(model=model_id)
    if lower.startswith("claude"):
        if not settings.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        return AnthropicClient(model=model_id)
    raise RuntimeError(f"Cannot resolve a provider for model '{model_id}'")


def run_model(model_id: str, client: LLMClient) -> dict[str, Any]:
    """Run every case for one model and return the aggregated metrics."""
    orchestrator = Orchestrator(client=client)
    sessions: dict[str, Session] = {}
    results: list[dict[str, Any]] = []

    for case in CASES:
        session = sessions.get(case.session_key)
        if session is None:
            session = Session(session_id=f"{model_id}-{case.session_key}")
            sessions[case.session_key] = session

        print(f"  · {case.id}: {case.question[:60]}…", flush=True)
        try:
            result = orchestrator.run(session, case.question)
        except Exception as exc:  # noqa: BLE001 - record and continue
            print(f"    !! {case.id} failed: {exc}", flush=True)
            results.append({"error": str(exc)})
            continue

        invoked = [tc["tool"] for tc in result.tool_calls]
        card_types = [c["card_type"] for c in result.evidence_cards]
        results.append(
            {
                "tool_ok": case.expected_tool in invoked
                and case.expected_card in card_types,
                "grounding_ok": result.numeric_verification.status == "verified"
                and not result.numeric_verification.ungrounded_numbers,
                "memo_ok": memo_compliant(result.answer_markdown),
                "latency_ms": result.telemetry.latency_ms,
                "tokens": result.telemetry.input_tokens
                + result.telemetry.output_tokens,
                "cost": result.telemetry.estimated_cost_usd,
            }
        )

    total = len(results) or 1
    costs = [r["cost"] for r in results if r.get("cost") is not None]
    avg_cost = sum(costs) / len(costs) if costs else None

    return {
        "model": model_id,
        "tool_accuracy": 100.0 * sum(1 for r in results if r.get("tool_ok")) / total,
        "grounding": 100.0 * sum(1 for r in results if r.get("grounding_ok")) / total,
        "memo": 100.0 * sum(1 for r in results if r.get("memo_ok")) / total,
        "avg_latency_s": sum(r.get("latency_ms", 0) for r in results) / total / 1000.0,
        "avg_tokens": sum(r.get("tokens", 0) for r in results) / total,
        "cost_per_1k": avg_cost * 1000.0 if avg_cost is not None else None,
    }


def _fmt_cost(cost_per_1k: float | None) -> str:
    if cost_per_1k is None:
        return "n/a"
    return f"~${cost_per_1k:,.2f}"


def render_table(rows: list[dict[str, Any]]) -> str:
    header = (
        "| Model | Tool Accuracy | Numeric Grounding | Memo Compliance | "
        "Avg Latency (s) | Avg Tokens / Query | Est. Cost / 1,000 Queries ($) |"
    )
    divider = "|---|---|---|---|---|---|---|"
    lines = [header, divider]
    for row in rows:
        lines.append(
            "| {model} | {tool:.0f}% | {ground:.0f}% | {memo:.0f}% | "
            "{lat:.2f} | {tok:,.0f} | {cost} |".format(
                model=row["model"],
                tool=row["tool_accuracy"],
                ground=row["grounding"],
                memo=row["memo"],
                lat=row["avg_latency_s"],
                tok=row["avg_tokens"],
                cost=_fmt_cost(row["cost_per_1k"]),
            )
        )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Offline price/quality benchmark for the airport investment agent."
    )
    parser.add_argument(
        "--models",
        default="",
        help="Comma-separated list of model ids (e.g. gemini-4-hydrogen,gemini-3.8-flash).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    models = [m.strip() for m in (args.models or "").split(",") if m.strip()]
    if not models:
        models = [get_settings().llm_model_active]

    seed()

    rows: list[dict[str, Any]] = []
    for model_id in models:
        print(f"\n== Benchmarking {model_id} ==", flush=True)
        try:
            client = _build_client(model_id)
        except Exception as exc:  # noqa: BLE001 - skip unconfigured models
            print(f"  !! Skipping {model_id}: {exc}", flush=True)
            continue
        rows.append(run_model(model_id, client))

    if not rows:
        print("\nNo models could be benchmarked (missing API keys?).")
        return 1

    table = render_table(rows)
    print("\n" + table)

    out_path = Path(__file__).resolve().parent / "last_benchmark.md"
    out_path.write_text(table + "\n", encoding="utf-8")
    print(f"\nSaved results to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
