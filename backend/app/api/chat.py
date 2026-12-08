"""HTTP API routes.

* ``POST /api/chat``     - run the agent for a user message.
* ``GET  /api/airports`` - list the seeded airports.
* ``GET  /api/health``   - liveness / readiness probe.

The ``ChatResponse`` contract is the single interface the frontend renders. All
metadata (evidence cards, provenance, assumptions, confidence, follow-ups) is
assembled deterministically in the orchestrator from real tool outputs.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..agent.llm_client import LLMConfigurationError, LLMProviderError
from ..agent.memory import session_store
from ..agent.orchestrator import ResponseTelemetry, run_agent
from ..agent.validator import NumericVerification
from ..analytics.schemas import DataProvenance
from ..config import get_settings
from ..data.db import list_airports

router = APIRouter(prefix="/api", tags=["agent"])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="User question.")
    session_id: str | None = Field(
        default=None, description="Reuse an existing session for context."
    )


class EvidenceCard(BaseModel):
    card_type: Literal[
        "ranking_table",
        "comparison_matrix",
        "long_haul_breakdown",
        "unmet_demand_proxy",
        "live_status",
    ]
    title: str
    data: dict[str, Any] = Field(
        default_factory=dict, description="Raw validated output of the Python tool."
    )


class ChatResponse(BaseModel):
    session_id: str
    answer_markdown: str
    evidence_cards: list[EvidenceCard] = Field(default_factory=list)
    provenance: list[DataProvenance] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"]
    suggested_followups: list[str] = Field(default_factory=list)
    llm_provider_active: str = Field(
        default="mock", description="Engine that produced this answer."
    )
    llm_model_active: str = Field(default="mock", description="Active model id.")
    numeric_verification: NumericVerification = Field(
        default_factory=NumericVerification,
        description="Deterministic numeric grounding verdict for the memo.",
    )
    telemetry: ResponseTelemetry = Field(
        default_factory=ResponseTelemetry,
        description="Latency / token / cost telemetry for this turn.",
    )


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """Run the tool-calling agent and return the structured answer."""
    settings = get_settings()
    session = session_store.get_or_create(request.session_id)
    try:
        result = run_agent(session, request.message)
    except LLMConfigurationError as exc:
        # Misconfiguration (e.g. explicit provider without a key) - surface a
        # clear, actionable banner rather than a generic 500.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMProviderError as exc:
        # A live provider call failed (401/404/429/5xx). Never downgrade to the
        # mock silently - surface the error to the UI.
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return ChatResponse(
        session_id=result.session_id or session.session_id,
        answer_markdown=result.answer_markdown,
        evidence_cards=[EvidenceCard(**card) for card in result.evidence_cards],
        provenance=[DataProvenance(**p) for p in result.provenance],
        assumptions=result.assumptions,
        confidence=result.confidence,  # type: ignore[arg-type]
        suggested_followups=result.suggested_followups,
        llm_provider_active=settings.llm_provider_active,
        llm_model_active=settings.llm_model_active,
        numeric_verification=result.numeric_verification,
        telemetry=result.telemetry,
    )


@router.get("/airports")
def airports() -> dict[str, Any]:
    """Return the seeded airport catalogue."""
    records = list_airports()
    return {"count": len(records), "airports": records}


@router.get("/health")
def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "llm_provider_active": settings.llm_provider_active,
        "llm_model_active": settings.llm_model_active,
    }
