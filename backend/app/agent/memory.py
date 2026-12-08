"""In-memory session store.

Tracks per-session conversational state:

* the last 10 messages (older turns are dropped),
* ``active_state`` - ``last_airports``, ``last_region``, ``current_weights`` and
  ``last_tool`` - so follow-ups such as "double the congestion weight" or "what
  about the second airport?" resolve reliably.

A compact ``state_summary`` (a single ``ACTIVE_STATE: {...}`` line) is injected
into the orchestrator context before each turn. This is intentionally
process-local (a dict) - the project does not require a database for sessions.
"""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..config import get_settings

# Maximum number of conversational messages retained per session.
MAX_HISTORY = 10


@dataclass
class ActiveState:
    """Structured conversational state used to resolve follow-up turns."""

    last_airports: list[str] = field(default_factory=list)
    last_region: str | None = None
    current_weights: dict[str, float] = field(default_factory=dict)
    last_tool: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "last_airports": self.last_airports,
            "last_region": self.last_region,
            "current_weights": self.current_weights,
            "last_tool": self.last_tool,
        }


@dataclass
class Session:
    session_id: str
    history: list[dict[str, Any]] = field(default_factory=list)
    active_state: ActiveState = field(default_factory=ActiveState)

    # -- history -----------------------------------------------------------
    def add_message(self, role: str, content: str) -> None:
        """Append a message and keep only the most recent ``MAX_HISTORY``."""
        self.history.append({"role": role, "content": content})
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]

    # -- active-state mutators --------------------------------------------
    def remember_airports(self, codes: list[str]) -> None:
        """Remember airports, ordered by **most recent turn first**."""
        ordered: list[str] = []
        for code in codes:
            code = str(code).upper()
            if code and code not in ordered:
                ordered.append(code)
        if not ordered:
            return
        existing = [c for c in self.active_state.last_airports if c not in ordered]
        self.active_state.last_airports = ordered + existing

    def set_region(self, region: str | None) -> None:
        if region:
            self.active_state.last_region = region

    def set_weights(self, weights: dict[str, float] | None) -> None:
        if not weights:
            return
        defaults = get_settings().scoring_weights
        normalised = {k: float(v) for k, v in weights.items() if v is not None}
        # Weights equal to the baseline defaults are treated as a reset: clear
        # ``current_weights`` so follow-ups stop offering a "reset" suggestion.
        if all(
            abs(normalised.get(k, defaults[k]) - defaults[k]) < 1e-9 for k in defaults
        ):
            self.active_state.current_weights = {}
            return
        self.active_state.current_weights = normalised

    def reset_weights(self) -> None:
        """Clear custom weights back to the baseline defaults."""
        self.active_state.current_weights = {}

    def set_last_tool(self, tool_name: str | None) -> None:
        if tool_name:
            self.active_state.last_tool = tool_name

    def update_from_tool(self, tool_name: str, arguments: dict[str, Any]) -> None:
        """Update active state from a dispatched tool call's arguments."""
        self.set_last_tool(tool_name)

        # Airports (single code or list, depending on the tool).
        codes: list[str] = []
        for key in (
            "airport_codes",
            "airports",
            "destinations",
            "spillover_airports",
        ):
            value = arguments.get(key)
            if isinstance(value, list):
                codes.extend(str(v) for v in value)
        for key in ("airport_code", "airport", "origin"):
            value = arguments.get(key)
            if isinstance(value, str) and value:
                codes.append(value)
        if codes:
            self.remember_airports(codes)

        # Region: only when the entry is a region name, not a 2-letter state.
        region_or_states = arguments.get("region_or_states")
        if isinstance(region_or_states, list):
            region = next(
                (str(r) for r in region_or_states if len(str(r)) > 2), None
            )
            if region:
                self.set_region(region)

        # Custom scoring weights.
        weights = arguments.get("weights")
        if isinstance(weights, dict):
            self.set_weights({k: float(v) for k, v in weights.items() if v is not None})

    def update_from_result(self, tool_name: str, payload: dict[str, Any]) -> None:
        """Enrich active state from a tool's *output* (e.g. ranked airports)."""
        codes: list[str] = []
        if tool_name == "rank_airports_by_region":
            codes = [a.get("iata") for a in payload.get("ranked_airports") or []]
        elif tool_name == "compare_airports":
            codes = [r.get("iata") for r in payload.get("comparison_matrix") or []]
            codes += payload.get("metro_peers") or []
        elif tool_name == "get_live_airport_status":
            codes = [s.get("iata") for s in payload.get("statuses") or []]
        elif tool_name in ("analyze_long_haul_share", "estimate_unmet_demand"):
            code = payload.get("airport_code")
            if code:
                codes = [code]
            codes += payload.get("catchment_airports") or []
        codes = [str(c) for c in codes if c]
        if codes:
            self.remember_airports(codes)

    # -- serialisation -----------------------------------------------------
    def state_summary(self) -> str:
        """Compact one-line summary injected into the orchestrator context."""
        return "ACTIVE_STATE: " + json.dumps(
            self.active_state.to_dict(), separators=(",", ":")
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "active_state": self.active_state.to_dict(),
            "history_length": len(self.history),
        }


class SessionStore:
    """Thread-safe in-memory store of :class:`Session` objects."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def get_or_create(self, session_id: str | None) -> Session:
        with self._lock:
            if session_id and session_id in self._sessions:
                return self._sessions[session_id]
            new_id = session_id or str(uuid.uuid4())
            session = Session(session_id=new_id)
            self._sessions[new_id] = session
            return session

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            return self._sessions.get(session_id)

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


# Module-level singleton used by the API layer.
session_store = SessionStore()
