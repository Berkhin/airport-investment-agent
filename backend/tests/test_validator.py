"""Tests for the deterministic numeric grounding validator ("code-as-a-judge").

These tests are pure-Python and do not touch the network or the LLM: they feed
hand-built tool outputs and memo strings straight into
:func:`verify_numeric_grounding`.
"""
from __future__ import annotations

import json

from app.agent.llm_client import LLMResponse, ToolCall
from app.agent.memory import Session
from app.agent.orchestrator import Orchestrator
from app.agent.validator import verify_numeric_grounding

# A representative ranking tool output (mirrors RankAirportsOutput).
TOOL_OUTPUTS = [
    {
        "region_or_states": ["New England"],
        "min_enplanements": 250_000,
        "weights": {
            "demand": 0.30,
            "congestion": 0.30,
            "yield_potential": 0.20,
            "headroom": 0.20,
        },
        "ranked_airports": [
            {
                "iata": "BOS",
                "aiai_score": 58.42,
                "demand_index": 71.0,
                "congestion_index": 44.0,
                "yield_potential_index": 30.0,
                "headroom_index": 20.0,
            },
            {
                "iata": "PVD",
                "aiai_score": 41.17,
                "demand_index": 30.0,
                "congestion_index": 22.0,
                "yield_potential_index": 18.0,
                "headroom_index": 12.0,
            },
        ],
    }
]


def test_valid_rounded_tool_numbers_pass() -> None:
    """Rounded / integer / percentage forms of real tool numbers are grounded."""
    answer = (
        "## Direct Takeaway\n"
        "BOS leads with an AIAI of 58.4 (58 on the rounded scale).\n\n"
        "## Key Metrics & Evidence\n"
        "- Demand 71, congestion 44, yield 30, headroom 20.\n"
        "- The congestion weight is 30% of the mix.\n"
    )
    result = verify_numeric_grounding(answer, TOOL_OUTPUTS)
    assert result.status == "verified"
    assert result.ungrounded_numbers == []
    assert result.checked_count > 0


def test_hallucinated_number_is_flagged() -> None:
    """A figure that no tool returned is caught as a warning."""
    answer = (
        "## Direct Takeaway\n"
        "BOS leads with an AIAI of 74.85, well above the field.\n"
    )
    result = verify_numeric_grounding(answer, TOOL_OUTPUTS)
    assert result.status == "warning"
    assert "74.85" in result.ungrounded_numbers


def test_iso_dates_and_ordinals_are_ignored() -> None:
    """ISO dates and markdown list ordinals are not treated as figures."""
    answer = (
        "1. As of 2025-12-31 the ranking is stable.\n"
        "2. BOS AIAI is 58.4.\n"
    )
    result = verify_numeric_grounding(answer, TOOL_OUTPUTS)
    assert result.status == "verified"
    assert result.ungrounded_numbers == []


def test_no_tool_outputs_is_skipped() -> None:
    """With nothing to ground against, the check is skipped."""
    result = verify_numeric_grounding("BOS scores 58.4.", [])
    assert result.status == "skipped"
    assert result.checked_count == 0
    assert result.ungrounded_numbers == []


def test_scale_and_unit_suffixed_numbers_are_extracted() -> None:
    """21M / 1.5x / 45min must not be stripped as identifiers (P1-9)."""
    tool_outputs = [{"enplanements": 21_000_000, "ratio": 1.5, "delay": 45}]

    grounded = "Enplanements hit 21M, a 1.5x rise, with 45min delays."
    assert verify_numeric_grounding(grounded, tool_outputs).status == "verified"

    # A hallucinated scale number must be caught, proving it is not stripped.
    result = verify_numeric_grounding("Enplanements hit 99M.", tool_outputs)
    assert result.status == "warning"
    assert "99" in result.ungrounded_numbers


class _RetryFakeClient:
    """Fake LLM: hallucinates a number on attempt 1, fixes it on attempt 2."""

    def __init__(self) -> None:
        self.calls = 0
        self.model = "fake-retry"

    def chat(self, messages, tools=None):  # noqa: ANN001, ANN201
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="t1",
                        name="rank_airports_by_region",
                        arguments={"region_or_states": ["New England"]},
                    )
                ]
            )
        if self.calls == 2:
            return LLMResponse(
                content=(
                    "## Direct Takeaway\nBOS leads with an AIAI of 99.99.\n\n"
                    "## Key Metrics & Evidence\n- fabricated.\n\n"
                    "## Bottleneck Diagnosis\n- n/a\n\n"
                    "## Assumptions, Scope & Uncertainty\n- n/a\n"
                )
            )
        # Retry: quote the real tool number.
        score = None
        for msg in reversed(messages):
            if msg.get("role") == "tool":
                try:
                    payload = json.loads(msg.get("content") or "{}")
                except json.JSONDecodeError:
                    continue
                ranked = payload.get("ranked_airports") or []
                if ranked:
                    score = ranked[0]["aiai_score"]
                    break
        return LLMResponse(
            content=(
                f"## Direct Takeaway\nBOS leads with an AIAI of {score}.\n\n"
                "## Key Metrics & Evidence\n- grounded.\n\n"
                "## Bottleneck Diagnosis\n- n/a\n\n"
                "## Assumptions, Scope & Uncertainty\n- n/a\n"
            )
        )


def test_orchestrator_single_corrective_retry() -> None:
    """The orchestrator retries once and the final memo is verified (P1-9)."""
    client = _RetryFakeClient()
    orchestrator = Orchestrator(client=client)
    session = Session(session_id="retry-test")

    result = orchestrator.run(session, "Rank New England airports")

    assert client.calls == 3  # tool call -> hallucinated memo -> corrected memo
    assert result.numeric_verification.retried is True
    assert result.numeric_verification.status == "verified"
