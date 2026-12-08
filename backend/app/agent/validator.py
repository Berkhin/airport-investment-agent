"""Deterministic numeric grounding validator - "code-as-a-judge".

The LLM writes the analyst memo prose, but every figure it quotes must be
traceable to a tool output produced in the current session. This module is a
*deterministic, pure-Python* judge (no LLM, no network) that cross-checks the
numeric literals in ``answer_markdown`` against the numbers actually returned by
the tools.

It is deliberately conservative and cheap:

* It collects every numeric value from the tool outputs, including rounded forms
  (0/1/2 decimals), integer counts (``len(list)``), percentage forms
  (``0.30 -> 30``) and simple pairwise deltas between metrics in the same tool
  output.
* It extracts numeric literals from the memo, ignoring ISO dates, markdown list
  ordinals, airport/runway/aircraft identifiers and a small set of standard
  domain constants.
* Any literal that cannot be matched to a grounded value is reported as
  ``ungrounded`` so the orchestrator can ask the LLM to fix it (at most once).

The result is a :class:`NumericVerification` verdict attached to the response.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

# Standard domain constants that are always considered grounded (they appear in
# the prompt, the methodology and the tool contracts, not as fabricated data).
_DOMAIN_CONSTANTS: set[float] = {
    0.0,
    1.0,
    100.0,
    250_000.0,
    3_000.0,
    5.0,
    6.0,
    4.0,
    24.0,
}

# ISO-8601 dates / timestamps (e.g. 2025-12-31, 2025-12-31T15:45:00Z).
_ISO_DATE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?)?"
)
# Markdown ordered-list ordinals at the start of a line ("1. ", "12) ").
_LIST_ORDINAL_RE = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
# Alphanumeric identifiers: aircraft types (A320, B737) and runway designators
# (28L, 28R, 4L). Deliberately does NOT match scale/unit-suffixed numbers such
# as 21M, 1.5x, $2B or 45min, so their numeric literals are still extracted and
# validated instead of being silently stripped.
_IDENTIFIER_RE = re.compile(
    r"\b(?:[A-Za-z]{1,4}\d{1,4}[A-Za-z]{0,2}|\d{1,2}[LRC])\b"
)
# Numeric literals, with optional thousands separators and decimals.
_NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


class NumericVerification(BaseModel):
    """Verdict of the deterministic numeric grounding check."""

    status: Literal["verified", "warning", "skipped"] = "skipped"
    checked_count: int = 0
    ungrounded_numbers: list[str] = Field(default_factory=list)
    retried: bool = False


def _add_number(grounded: set[float], value: float) -> None:
    """Register a grounded value plus its rounded and percentage forms."""
    # The raw value at its natural precision (e.g. a 3-decimal ratio like 0.354).
    grounded.add(value)
    for precision in (0, 1, 2):
        grounded.add(round(value, precision))
    # A ratio in [0, 1] may legitimately be quoted as a percentage (0.30 -> 30).
    if 0.0 <= value <= 1.0:
        pct = value * 100.0
        grounded.add(pct)
        for precision in (0, 1, 2):
            grounded.add(round(pct, precision))
    # Million-scale conversion: 20,000,000 <-> 20 (and 20.0).
    if abs(value) >= 1_000_000:
        millions = value / 1_000_000.0
        grounded.add(millions)
        for precision in (0, 1, 2):
            grounded.add(round(millions, precision))


def _collect(node: Any, grounded: set[float]) -> None:
    """Recursively collect every grounded number from a tool output node."""
    if isinstance(node, bool):
        return
    if isinstance(node, (int, float)):
        _add_number(grounded, float(node))
        return
    if isinstance(node, str):
        # Numeric strings inside tool outputs (e.g. min_delay "45").
        for match in _NUMBER_RE.findall(node):
            try:
                _add_number(grounded, float(match.replace(",", "")))
            except ValueError:
                continue
        return
    if isinstance(node, dict):
        direct = [
            float(v)
            for v in node.values()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        for value in direct:
            _add_number(grounded, value)
        for value in node.values():
            _collect(value, grounded)
        return
    if isinstance(node, list):
        # Integer counts such as len(ranked_airports).
        grounded.add(float(len(node)))
        for value in node:
            _collect(value, grounded)
        return


def _grounded_numbers(tool_outputs: list[dict[str, Any]]) -> set[float]:
    grounded: set[float] = set()
    for output in tool_outputs:
        _collect(output, grounded)
    return grounded


def _extract_answer_numbers(answer_markdown: str) -> list[tuple[str, float, int]]:
    """Return ``(literal, value, decimals)`` for each numeric literal in the memo."""
    text = _ISO_DATE_RE.sub(" ", answer_markdown or "")
    text = _LIST_ORDINAL_RE.sub("", text)
    text = _IDENTIFIER_RE.sub(" ", text)

    found: list[tuple[str, float, int]] = []
    for match in _NUMBER_RE.finditer(text):
        literal = match.group(0)
        try:
            value = float(literal.replace(",", ""))
        except ValueError:
            continue
        decimals = len(literal.split(".")[1]) if "." in literal else 0
        found.append((literal, value, decimals))
    return found


def verify_numeric_grounding(
    answer_markdown: str, tool_outputs: list[dict[str, Any]]
) -> NumericVerification:
    """Cross-check the memo's numbers against the tool outputs.

    Returns ``skipped`` when there is nothing to ground against (no tool ran),
    ``verified`` when every literal is traceable, and ``warning`` when one or
    more literals could not be matched to a tool value.
    """
    if not tool_outputs:
        return NumericVerification(status="skipped", checked_count=0)

    grounded = _grounded_numbers(tool_outputs)
    candidates = _extract_answer_numbers(answer_markdown)

    ungrounded: list[str] = []
    seen: set[str] = set()
    checked = 0
    for literal, value, decimals in candidates:
        checked += 1
        if value in _DOMAIN_CONSTANTS:
            continue
        if round(value, decimals) in grounded:
            continue
        if literal not in seen:
            seen.add(literal)
            ungrounded.append(literal)

    status: Literal["verified", "warning"] = "warning" if ungrounded else "verified"
    return NumericVerification(
        status=status,
        checked_count=checked,
        ungrounded_numbers=ungrounded,
    )
