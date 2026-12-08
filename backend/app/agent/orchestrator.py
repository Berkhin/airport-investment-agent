"""Agent orchestrator: tool-calling loop with deterministic metadata assembly.

The orchestrator drives the conversation:

1. Build the message list (system prompt + state summary + history + user turn).
2. Ask the LLM for the next action.
3. If it requests tools, dispatch them through the registry, append the
   results, and loop - up to ``max_agent_steps`` times.
4. When the LLM returns a final text answer, collect every tool result and
   build the response metadata **deterministically in Python**: evidence cards,
   aggregated provenance, assumptions/limitations, the overall confidence
   (the lowest confidence across invoked tools) and suggested follow-ups.

The LLM only writes the analyst memo (``answer_markdown``); it never fabricates
JSON metadata.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from ..config import get_settings
from .llm_client import LLMClient, MockLLMClient, get_llm_client
from .memory import ActiveState, Session
from .pricing import estimate_cost_usd
from .prompts import (
    SYSTEM_PROMPT,
    build_grounding_retry_instruction,
    build_state_instructions,
    build_tool_instructions,
)
from .tool_registry import dispatch_tool, get_tool_definitions
from .validator import NumericVerification, verify_numeric_grounding

logger = logging.getLogger(__name__)

# Map each deterministic tool to the evidence-card type it produces.
_TOOL_CARD_TYPE: dict[str, str] = {
    "rank_airports_by_region": "ranking_table",
    "compare_airports": "comparison_matrix",
    "analyze_long_haul_share": "long_haul_breakdown",
    "estimate_unmet_demand": "unmet_demand_proxy",
    "get_live_airport_status": "live_status",
}

_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
_RANK_CONFIDENCE = {v: k for k, v in _CONFIDENCE_RANK.items()}


class ResponseTelemetry(BaseModel):
    """Cost / latency / token telemetry for a single agent turn."""

    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    estimated_cost_usd: float | None = None
    tool_calls_count: int = 0


@dataclass
class AgentResponse:
    answer_markdown: str
    evidence_cards: list[dict[str, Any]] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    confidence: str = "medium"
    suggested_followups: list[str] = field(default_factory=list)
    session_id: str | None = None
    steps: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    numeric_verification: NumericVerification = field(
        default_factory=NumericVerification
    )
    telemetry: ResponseTelemetry = field(default_factory=ResponseTelemetry)


def _serialise(result: BaseModel) -> dict[str, Any]:
    return result.model_dump(mode="json")


def _dedupe_strings(items: list[Any]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = str(item).strip()
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _dedupe_provenance(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate provenance records by ``source``.

    When the same source appears more than once within a single turn (e.g. as
    both ``live`` and ``cached_snapshot``), the ``live`` record wins and the
    duplicate ``cached_snapshot`` badge is dropped, so the UI never shows the
    same source twice with contradictory freshness.
    """
    by_source: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in items:
        source = str(item.get("source"))
        if source not in by_source:
            by_source[source] = item
            order.append(source)
            continue
        existing = by_source[source]
        if existing.get("mode") != "live" and item.get("mode") == "live":
            by_source[source] = item
    return [by_source[source] for source in order]


def _inject_weights(
    tool_name: str, arguments: dict[str, Any], state: ActiveState
) -> dict[str, Any]:
    """Deterministically inject the session's custom weights into a comparison.

    If the user has re-weighted the model and the LLM calls ``compare_airports``
    without passing ``weights``, the active custom weights are injected so the
    comparison's ``aiai_score`` matches the ranking **in code**, not just via the
    prompt. Baseline-default weights are left untouched.
    """
    if tool_name != "compare_airports":
        return arguments
    if arguments.get("weights"):
        return arguments
    current = state.current_weights
    if not current:
        return arguments
    defaults = get_settings().scoring_weights
    if all(
        abs(float(current.get(k, defaults[k])) - defaults[k]) < 1e-9 for k in defaults
    ):
        return arguments  # already the baseline defaults
    merged = dict(arguments)
    merged["weights"] = dict(current)
    return merged


def _card_title(tool_name: str, payload: dict[str, Any]) -> str:
    if tool_name == "rank_airports_by_region":
        regions = ", ".join(payload.get("region_or_states") or [])
        return f"AIAI Ranking — {regions}" if regions else "AIAI Ranking"
    if tool_name == "compare_airports":
        codes = [r.get("iata") for r in payload.get("comparison_matrix") or []]
        joined = " vs ".join(c for c in codes if c)
        return f"Comparison — {joined}" if joined else "Airport Comparison"
    if tool_name == "analyze_long_haul_share":
        return f"Long-haul Breakdown — {payload.get('airport_code', '')}".strip()
    if tool_name == "estimate_unmet_demand":
        return f"Unmet Demand Proxy — {payload.get('airport_code', '')}".strip()
    if tool_name == "get_live_airport_status":
        codes = [s.get("iata") for s in payload.get("statuses") or []]
        joined = ", ".join(c for c in codes if c)
        return f"Live Status — {joined}" if joined else "Live Status"
    return tool_name


def _suggest_followups(
    tool_name: str, payload: dict[str, Any], state: ActiveState
) -> list[str]:
    """Derive 2-3 actionable follow-ups from the last tool + active state."""
    airports = state.last_airports
    region = state.last_region
    suggestions: list[str] = []

    if tool_name == "rank_airports_by_region":
        if state.current_weights:
            # The user just re-weighted the model - offer a reset instead of
            # suggesting yet another weight tweak.
            suggestions.append("Reset weights to default")
            if len(airports) >= 2:
                suggestions.append(f"Compare {airports[0]} and {airports[1]} side by side")
            if airports:
                suggestions.append(f"Get live FAA status for {airports[0]}")
        else:
            if region:
                suggestions.append(
                    f"Recalculate the {region} ranking with double weight on congestion"
                )
            if len(airports) >= 2:
                suggestions.append(f"Compare {airports[0]} and {airports[1]} side by side")
            elif airports:
                suggestions.append(f"Compare {airports[0]} with its metro-basin peers")
            if airports:
                suggestions.append(f"Estimate unmet demand pressure at {airports[0]}")

    elif tool_name == "compare_airports":
        codes = [r.get("iata") for r in payload.get("comparison_matrix") or []]
        if len(codes) >= 2:
            suggestions.append(
                f"Expand the comparison to the {codes[0]}/{codes[1]} metro-basin peers"
            )
        if codes:
            suggestions.append(
                f"Analyse the long-haul passenger vs cargo split for {codes[0]}"
            )
            suggestions.append(f"Get live FAA status for {', '.join(codes[:3])}")

    elif tool_name == "analyze_long_haul_share":
        code = payload.get("airport_code", "")
        suggestions.append(
            f"Re-run the long-haul analysis for {code} with a 4000-mile threshold"
        )
        suggestions.append(f"Show the passenger-only long-haul view for {code}")
        if region:
            suggestions.append(f"Rank the {region} region by AIAI")

    elif tool_name == "estimate_unmet_demand":
        code = payload.get("airport_code", "")
        peers = payload.get("catchment_airports") or []
        if peers:
            suggestions.append(f"Compare {code} with its catchment peers {'/'.join(peers)}")
        suggestions.append(f"Get live FAA status for {code}")
        if region:
            suggestions.append(f"Rank the region containing {code} by AIAI")
        else:
            suggestions.append(f"Compare {code} with a peer gateway by AIAI")

    elif tool_name == "get_live_airport_status":
        codes = [s.get("iata") for s in payload.get("statuses") or []]
        if len(codes) >= 2:
            suggestions.append(f"Compare {codes[0]} and {codes[1]} side by side")
        if codes:
            suggestions.append(f"Estimate unmet demand pressure at {codes[0]}")
        if region:
            suggestions.append(f"Rank the {region} region by AIAI")

    suggestions.append("Show the AIAI ranking for the relevant region")

    return _dedupe_strings(suggestions)[:3]


class Orchestrator:
    def __init__(self, client: LLMClient | None = None) -> None:
        self.client = client or get_llm_client()
        self.max_steps = get_settings().max_agent_steps

    def run(self, session: Session, user_message: str) -> AgentResponse:
        started = time.perf_counter()
        session.add_message("user", user_message)

        # The system + tool prefix is 100% static across turns so it stays
        # byte-identical and eligible for provider implicit prefix caching. The
        # dynamic ACTIVE_STATE summary is injected as a trailing context block on
        # the *current user message* instead of a system message.
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": build_tool_instructions()},
            {"role": "system", "content": build_state_instructions()},
        ]
        # Replay prior history (excluding the just-added user turn duplication).
        for msg in session.history[:-1]:
            messages.append({"role": msg["role"], "content": msg["content"]})
        messages.append(
            {
                "role": "user",
                "content": f"{user_message}\n\n{session.state_summary()}",
            }
        )

        tools = get_tool_definitions()
        collected: list[tuple[str, dict[str, Any]]] = []
        tool_calls_meta: list[dict[str, Any]] = []
        answer = ""
        steps = 0
        input_tokens = 0
        output_tokens = 0
        cached_tokens = 0

        for step in range(self.max_steps):
            steps = step + 1
            response = self.client.chat(messages, tools=tools)
            input_tokens += response.input_tokens
            output_tokens += response.output_tokens
            cached_tokens += response.cached_tokens

            if not response.tool_calls:
                answer = response.content or ""
                break

            # Record the assistant's tool-call turn. ``thought_signature`` is
            # carried through so Gemini 3+/4 can replay the call in history.
            messages.append(
                {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                            "thought_signature": tc.thought_signature,
                        }
                        for tc in response.tool_calls
                    ],
                }
            )

            for tc in response.tool_calls:
                arguments = _inject_weights(tc.name, tc.arguments, session.active_state)
                try:
                    result = dispatch_tool(tc.name, arguments)
                    payload = _serialise(result)
                    succeeded = True
                except Exception as exc:  # noqa: BLE001 - surface tool errors to the LLM
                    payload = {"error": str(exc), "tool": tc.name}
                    succeeded = False

                collected.append((tc.name, payload))
                tool_calls_meta.append({"tool": tc.name, "arguments": arguments})

                # Track active state only after the tool call actually succeeded.
                if succeeded:
                    session.update_from_tool(tc.name, arguments)
                    session.update_from_result(tc.name, payload)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(payload),
                    }
                )
        else:
            # Loop exhausted without a final answer.
            answer = (
                "I reached the maximum number of analysis steps. "
                "Here are the results gathered so far."
            )

        if not answer:
            answer = "Analysis complete. See the evidence cards for details."

        # ------------------------------------------------------------------
        # Deterministic numeric grounding ("code-as-a-judge") + single retry.
        # ------------------------------------------------------------------
        tool_outputs = [payload for _, payload in collected if "error" not in payload]
        verification = verify_numeric_grounding(answer, tool_outputs)
        if verification.ungrounded_numbers and not isinstance(
            self.client, MockLLMClient
        ):
            retry_messages = messages + [
                {"role": "assistant", "content": answer},
                {
                    "role": "user",
                    "content": build_grounding_retry_instruction(
                        verification.ungrounded_numbers
                    ),
                },
            ]
            try:
                retry_response = self.client.chat(retry_messages, tools=tools)
                input_tokens += retry_response.input_tokens
                output_tokens += retry_response.output_tokens
                cached_tokens += retry_response.cached_tokens
                if retry_response.content and not retry_response.tool_calls:
                    answer = retry_response.content
            except Exception:  # noqa: BLE001 - a failed retry keeps the original memo
                logger.exception("Numeric grounding retry failed")
            verification = verify_numeric_grounding(answer, tool_outputs)
            verification.retried = True

        session.add_message("assistant", answer)

        # ------------------------------------------------------------------
        # Deterministic metadata assembly (never delegated to the LLM).
        # ------------------------------------------------------------------
        evidence_cards: list[dict[str, Any]] = []
        provenance: list[dict[str, Any]] = []
        assumptions: list[Any] = []
        confidences: list[str] = []

        for tool_name, payload in collected:
            if "error" in payload:
                continue
            card_type = _TOOL_CARD_TYPE.get(tool_name)
            if card_type:
                evidence_cards.append(
                    {
                        "card_type": card_type,
                        "title": _card_title(tool_name, payload),
                        "data": payload,
                    }
                )
            provenance.extend(payload.get("provenance") or [])
            assumptions.extend(payload.get("assumptions") or [])
            assumptions.extend(payload.get("limitations") or [])
            if payload.get("confidence"):
                confidences.append(str(payload["confidence"]))

        confidence = _RANK_CONFIDENCE[
            min((_CONFIDENCE_RANK.get(c, 1) for c in confidences), default=1)
        ]

        last_tool = collected[-1][0] if collected else ""
        last_payload = collected[-1][1] if collected else {}
        followups = _suggest_followups(last_tool, last_payload, session.active_state)

        latency_ms = int((time.perf_counter() - started) * 1000)
        model_id = getattr(self.client, "model", None) or get_settings().llm_model_active
        telemetry = ResponseTelemetry(
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            estimated_cost_usd=estimate_cost_usd(
                model_id, input_tokens, output_tokens, cached_tokens
            ),
            tool_calls_count=len(tool_calls_meta),
        )

        return AgentResponse(
            answer_markdown=answer,
            evidence_cards=evidence_cards,
            provenance=_dedupe_provenance(provenance),
            assumptions=_dedupe_strings(assumptions),
            confidence=confidence,
            suggested_followups=followups,
            session_id=session.session_id,
            steps=steps,
            tool_calls=tool_calls_meta,
            numeric_verification=verification,
            telemetry=telemetry,
        )


def run_agent(session: Session, user_message: str) -> AgentResponse:
    """Convenience wrapper creating a fresh orchestrator per call."""
    return Orchestrator().run(session, user_message)
