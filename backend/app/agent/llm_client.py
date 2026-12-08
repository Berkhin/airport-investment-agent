"""LLM provider abstraction.

Three live providers are supported, each via its official SDK:

* :class:`GoogleGenAIClient` - the ``google-genai`` SDK (Gemini).
* :class:`OpenAIClient`       - the ``openai`` SDK.
* :class:`AnthropicClient`    - the ``anthropic`` SDK.

All expose the :meth:`LLMClient.chat` interface returning an
:class:`LLMResponse` with optional tool calls. The provider is selected by
:func:`get_llm_client`:

* ``LLM_PROVIDER=auto`` (default) picks the first configured key in the order
  Gemini -> OpenAI -> Anthropic.
* An explicit ``LLM_PROVIDER`` (``google``/``gemini``/``openai``/``anthropic``)
  overrides auto-detection.
* :class:`MockLLMClient` is used **only** when no API key is set at all.

A live API error (401/404/429/5xx) is **never** silently downgraded to the
mock: it raises :class:`LLMProviderError`, which the API surfaces as a clear
banner in the UI.

The mock routes to the *exact* five contract tool names:

* ``rank_airports_by_region``
* ``compare_airports``
* ``analyze_long_haul_share``
* ``estimate_unmet_demand``
* ``get_live_airport_status``

It also understands follow-ups such as "double the congestion weight" by
reading the compact ``ACTIVE_STATE`` summary the orchestrator injects.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..config import get_settings

logger = logging.getLogger(__name__)


class LLMConfigurationError(RuntimeError):
    """Raised when the selected provider is missing its API key."""


class LLMProviderError(RuntimeError):
    """Raised when a live provider call fails (never downgraded to mock)."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # Gemini 3+/4 attach a per-part ``thought_signature`` to function calls;
    # it must be echoed back verbatim when the call is replayed in history.
    thought_signature: str | None = None


@dataclass
class LLMResponse:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    # Token usage metadata (summed across tool-calling steps by the orchestrator).
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0


class LLMClient(Protocol):
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


# ---------------------------------------------------------------------------
# Google GenAI SDK
# ---------------------------------------------------------------------------
class GoogleGenAIClient:
    """Google Gemini client built on the ``google-genai`` SDK.

    The orchestrator speaks an OpenAI-style message list (``system`` / ``user``
    / ``assistant`` with ``tool_calls`` / ``tool``). This client translates that
    list into the GenAI ``contents`` + ``system_instruction`` shape, including
    ``function_call`` and ``function_response`` parts, so the multi-turn
    tool-calling loop works end to end.
    """

    def __init__(self, model: str | None = None) -> None:
        settings = get_settings()
        self.api_key = settings.google_api_key
        self.model = model or settings.google_model
        self.temperature = settings.llm_temperature
        self.timeout = settings.llm_timeout_seconds

    # -- message translation ----------------------------------------------
    @staticmethod
    def _system_instruction(messages: list[dict[str, Any]]) -> str | None:
        """Collapse every ``system`` message into one system instruction."""
        parts = [
            str(m.get("content"))
            for m in messages
            if m.get("role") == "system" and m.get("content")
        ]
        return "\n\n".join(parts) or None

    @staticmethod
    def _to_contents(messages: list[dict[str, Any]], types: Any) -> list[Any]:
        """Translate OpenAI-style messages into GenAI ``Content`` objects."""
        contents: list[Any] = []
        for msg in messages:
            role = msg.get("role")
            if role == "system":
                continue
            if role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part(text=msg.get("content") or "")],
                    )
                )
            elif role == "assistant":
                parts: list[Any] = []
                if msg.get("content"):
                    parts.append(types.Part(text=msg["content"]))
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                    part_kwargs: dict[str, Any] = {
                        "function_call": types.FunctionCall(
                            name=fn.get("name"),
                            args=args,
                            id=tc.get("id"),
                        )
                    }
                    signature = tc.get("thought_signature")
                    if signature:
                        part_kwargs["thought_signature"] = signature
                    parts.append(types.Part(**part_kwargs))
                if not parts:
                    parts.append(types.Part(text=""))
                contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                try:
                    response = json.loads(msg.get("content") or "{}")
                except (json.JSONDecodeError, TypeError):
                    response = {"result": msg.get("content")}
                if not isinstance(response, dict):
                    response = {"result": response}
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part(
                                function_response=types.FunctionResponse(
                                    name=msg.get("name") or "",
                                    response=response,
                                    id=msg.get("tool_call_id"),
                                )
                            )
                        ],
                    )
                )
        return contents

    @staticmethod
    def _to_tools(tools: list[dict[str, Any]], types: Any) -> list[Any]:
        declarations = [
            types.FunctionDeclaration(
                name=t["function"]["name"],
                description=t["function"].get("description", ""),
                parameters=t["function"].get("parameters"),
            )
            for t in tools
        ]
        return [types.Tool(function_declarations=declarations)]

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        # Imported lazily so the dependency stays optional at import time.
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        client = genai.Client(api_key=self.api_key)

        config = types.GenerateContentConfig(
            temperature=self.temperature,
            system_instruction=self._system_instruction(messages),
            # google-genai's ``HttpOptions.timeout`` is expressed in
            # MILLISECONDS, so the seconds-based ``LLM_TIMEOUT_SECONDS`` setting
            # is converted here to make Gemini respect the configured timeout.
            http_options=types.HttpOptions(timeout=int(self.timeout * 1000)),
        )
        if tools:
            config.tools = self._to_tools(tools, types)

        contents = self._to_contents(messages, types)

        logger.debug(
            "Gemini request: model=%s contents=%d tools=%s",
            self.model,
            len(contents),
            bool(tools),
        )
        try:
            response = client.models.generate_content(
                model=self.model, contents=contents, config=config
            )
        except Exception as exc:  # noqa: BLE001 - surface a clean provider error
            logger.exception("Gemini generate_content failed (model=%s)", self.model)
            raise LLMProviderError(f"Gemini request failed: {exc}") from exc

        tool_calls: list[ToolCall] = []
        text_parts: list[str] = []
        for candidate in response.candidates or []:
            content = getattr(candidate, "content", None)
            if content is None:
                continue
            for part in content.parts or []:
                fc = getattr(part, "function_call", None)
                if fc is not None:
                    tool_calls.append(
                        ToolCall(
                            id=getattr(fc, "id", None) or fc.name,
                            name=fc.name,
                            arguments=dict(fc.args or {}),
                            thought_signature=getattr(
                                part, "thought_signature", None
                            ),
                        )
                    )
                elif getattr(part, "text", None):
                    text_parts.append(part.text)

        if not tool_calls and not text_parts:
            logger.warning(
                "Gemini returned no content (model=%s, feedback=%s)",
                self.model,
                getattr(response, "prompt_feedback", None),
            )

        usage = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        cached_tokens = int(getattr(usage, "cached_content_token_count", 0) or 0)

        return LLMResponse(
            content="\n".join(text_parts) or None,
            tool_calls=tool_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )


# ---------------------------------------------------------------------------
# OpenAI SDK
# ---------------------------------------------------------------------------
class OpenAIClient:
    """Direct OpenAI client built on the official ``openai`` SDK.

    The orchestrator already speaks the OpenAI message/tool shape, so this
    adapter is a thin pass-through. The only translation needed is stripping
    the Gemini-only ``thought_signature`` field from replayed tool calls.
    """

    def __init__(self, model: str | None = None) -> None:
        settings = get_settings()
        self.api_key = settings.openai_api_key
        self.model = model or settings.openai_model
        self.temperature = settings.llm_temperature
        self.timeout = settings.llm_timeout_seconds

    @staticmethod
    def _sanitize(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        clean: list[dict[str, Any]] = []
        for msg in messages:
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                tool_calls = [
                    {
                        "id": tc.get("id"),
                        "type": tc.get("type", "function"),
                        "function": tc.get("function") or {},
                    }
                    for tc in msg["tool_calls"]
                ]
                clean.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or None,
                        "tool_calls": tool_calls,
                    }
                )
            else:
                clean.append({k: v for k, v in msg.items() if k != "thought_signature"})
        return clean

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        from openai import OpenAI  # type: ignore

        client = OpenAI(api_key=self.api_key, timeout=self.timeout)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self._sanitize(messages),
            "temperature": self.temperature,
        }
        if tools:
            kwargs["tools"] = tools

        logger.debug("OpenAI request: model=%s tools=%s", self.model, bool(tools))
        try:
            response = client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - surface a clean provider error
            logger.exception("OpenAI chat.completions failed (model=%s)", self.model)
            raise LLMProviderError(f"OpenAI request failed: {exc}") from exc

        choice = response.choices[0].message
        tool_calls: list[ToolCall] = []
        for tc in choice.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}
            tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        usage = getattr(response, "usage", None)
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        details = getattr(usage, "prompt_tokens_details", None)
        cached_tokens = int(getattr(details, "cached_tokens", 0) or 0)

        return LLMResponse(
            content=choice.content or None,
            tool_calls=tool_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )


# ---------------------------------------------------------------------------
# Anthropic SDK
# ---------------------------------------------------------------------------
class AnthropicClient:
    """Direct Anthropic client built on the official ``anthropic`` SDK.

    Translates the orchestrator's OpenAI-style message list into the Anthropic
    ``system`` + ``messages`` shape (``tool_use`` / ``tool_result`` content
    blocks) and back.
    """

    def __init__(self, model: str | None = None) -> None:
        settings = get_settings()
        self.api_key = settings.anthropic_api_key
        self.model = model or settings.anthropic_model
        self.temperature = settings.llm_temperature
        self.timeout = settings.llm_timeout_seconds
        self.max_tokens = 4096

    @staticmethod
    def _system(messages: list[dict[str, Any]]) -> str | None:
        parts = [
            str(m.get("content"))
            for m in messages
            if m.get("role") == "system" and m.get("content")
        ]
        return "\n\n".join(parts) or None

    @staticmethod
    def _to_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role")
            if role == "system":
                continue
            if role == "user":
                out.append({"role": "user", "content": msg.get("content") or ""})
            elif role == "assistant":
                blocks: list[dict[str, Any]] = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.get("id"),
                            "name": fn.get("name"),
                            "input": args,
                        }
                    )
                if not blocks:
                    blocks.append({"type": "text", "text": ""})
                out.append({"role": "assistant", "content": blocks})
            elif role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id"),
                    "content": msg.get("content") or "",
                }
                # Merge consecutive tool results into one user turn (Anthropic
                # requires alternating roles).
                if out and out[-1]["role"] == "user" and isinstance(
                    out[-1]["content"], list
                ):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    @staticmethod
    def _to_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "name": t["function"]["name"],
                "description": t["function"].get("description", ""),
                "input_schema": t["function"].get("parameters")
                or {"type": "object", "properties": {}},
            }
            for t in tools
        ]

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        from anthropic import Anthropic  # type: ignore

        client = Anthropic(api_key=self.api_key, timeout=self.timeout)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "messages": self._to_messages(messages),
        }
        system = self._system(messages)
        if system:
            # Mark the system block as an ephemeral cache breakpoint so the
            # static system + tools prefix is cached (see ARCHITECTURE.md §8.2).
            kwargs["system"] = [
                {
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        if tools:
            tools_payload = self._to_tools(tools)
            if tools_payload:
                # Cache breakpoint on the final tool schema caches the whole
                # static tools block.
                tools_payload[-1]["cache_control"] = {"type": "ephemeral"}
            kwargs["tools"] = tools_payload

        logger.debug("Anthropic request: model=%s tools=%s", self.model, bool(tools))
        try:
            response = client.messages.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - surface a clean provider error
            logger.exception("Anthropic messages.create failed (model=%s)", self.model)
            raise LLMProviderError(f"Anthropic request failed: {exc}") from exc

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in response.content or []:
            block_type = getattr(block, "type", None)
            if block_type == "text":
                text_parts.append(block.text)
            elif block_type == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=block.id,
                        name=block.name,
                        arguments=dict(block.input or {}),
                    )
                )

        usage = getattr(response, "usage", None)
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        cached_tokens = int(getattr(usage, "cache_read_input_tokens", 0) or 0)

        return LLMResponse(
            content="\n".join(text_parts) or None,
            tool_calls=tool_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )


# ---------------------------------------------------------------------------
# Offline mock
# ---------------------------------------------------------------------------
class MockLLMClient:
    """Deterministic offline client used when no API key is configured.

    It performs a single tool call based on keyword matching, then returns a
    templated investment memo built from the tool's own numbers. This keeps the
    demo fully functional without network access and without the mock inventing
    any figure that a tool did not return.
    """

    # Matches 3-4 letter uppercase tokens, i.e. IATA/ICAO airport codes.
    _CODE_RE = re.compile(r"\b[A-Z]{3,4}\b")
    # The orchestrator injects a compact "ACTIVE_STATE: {...}" system line.
    _STATE_RE = re.compile(r"ACTIVE_STATE:\s*(\{.*\})")

    # Natural-language airport aliases -> IATA (lower-case keys). Matched on
    # word boundaries so "la" never matches inside "Atlanta"/"Dallas".
    _CITY_ALIASES: dict[str, str] = {
        "santa ana": "SNA",
        "john wayne": "SNA",
        "los angeles": "LAX",
        "la": "LAX",
        "san francisco": "SFO",
        "anchorage": "ANC",
        "boston": "BOS",
        "new york": "JFK",
        "chicago": "ORD",
        "seattle": "SEA",
    }

    # Region names the user might reference in prose.
    _REGION_ALIASES: dict[str, str] = {
        "new england": "New England",
    }

    # User-facing sub-index keyword -> canonical weight key.
    _WEIGHT_KEYWORDS: dict[str, str] = {
        "demand": "demand",
        "congestion": "congestion",
        "yield": "yield_potential",
        "headroom": "headroom",
    }

    _MULTIPLIERS: dict[str, float] = {
        "double": 2.0,
        "twice": 2.0,
        "triple": 3.0,
        "quadruple": 4.0,
        "halve": 0.5,
        "half": 0.5,
    }

    _DEFAULT_WEIGHTS: dict[str, float] = {
        "demand": 0.30,
        "congestion": 0.30,
        "yield_potential": 0.20,
        "headroom": 0.20,
    }

    def __init__(self) -> None:
        self._step = 0
        self.model = "mock"

    # -- parsing helpers ---------------------------------------------------
    @classmethod
    def _extract_codes(cls, text: str) -> list[str]:
        seen: list[str] = []
        for code in cls._CODE_RE.findall(text or ""):
            if code not in seen:
                seen.append(code)
        return seen

    @classmethod
    def _extract_region(cls, text: str) -> str | None:
        lowered = (text or "").lower()
        for alias, region in cls._REGION_ALIASES.items():
            if alias in lowered:
                return region
        return None

    @classmethod
    def _resolve_airports(cls, text: str, codes: list[str]) -> list[str]:
        lowered = (text or "").lower()
        resolved = list(codes)
        # Match aliases on word boundaries (so "la" never matches inside
        # "Atlanta"/"Dallas") and order the resolved codes by their position in
        # the text, so "Compare LA and Santa Ana" -> ["LAX", "SNA"].
        matches: list[tuple[int, str]] = []
        for alias, iata in cls._CITY_ALIASES.items():
            match = re.search(r"\b" + re.escape(alias) + r"\b", lowered)
            if match:
                matches.append((match.start(), iata))
        matches.sort(key=lambda m: m[0])
        for _, iata in matches:
            if iata not in resolved:
                resolved.append(iata)
        return resolved

    @classmethod
    def _parse_state(cls, messages: list[dict[str, Any]]) -> dict[str, Any]:
        # The ACTIVE_STATE block is injected as a trailing context block on the
        # current user message (to keep the system+tools prefix cacheable), so
        # search every message rather than only system messages.
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, str):
                match = cls._STATE_RE.search(content)
                if match:
                    try:
                        return json.loads(match.group(1))
                    except json.JSONDecodeError:
                        return {}
        return {}

    @classmethod
    def _is_weight_adjustment(cls, lowered: str) -> bool:
        has_weight_cue = any(
            cue in lowered
            for cue in ("weight", "reweight", "re-weight", "recalculate")
        )
        has_subindex = any(kw in lowered for kw in cls._WEIGHT_KEYWORDS)
        return has_weight_cue and has_subindex

    @classmethod
    def _is_weight_reset(cls, lowered: str) -> bool:
        """True for "reset weights to default" (but not "reset the congestion weight")."""
        has_reset_cue = any(
            cue in lowered for cue in ("reset", "default", "baseline", "clear")
        )
        has_subindex = any(kw in lowered for kw in cls._WEIGHT_KEYWORDS)
        return has_reset_cue and "weight" in lowered and not has_subindex

    @classmethod
    def _adjusted_weights(
        cls, lowered: str, base: dict[str, float] | None
    ) -> dict[str, float]:
        weights = {
            key: float((base or {}).get(key, default))
            for key, default in cls._DEFAULT_WEIGHTS.items()
        }
        multiplier = next(
            (mult for word, mult in cls._MULTIPLIERS.items() if word in lowered), None
        )
        if multiplier is not None:
            for keyword, key in cls._WEIGHT_KEYWORDS.items():
                if keyword in lowered:
                    weights[key] = weights[key] * multiplier
        return weights

    # -- main entry point --------------------------------------------------
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self._step += 1
        last_user = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )
        # Strip the injected ACTIVE_STATE block so it never pollutes keyword
        # matching (its JSON keys contain words like "congestion"/"weights").
        text = self._STATE_RE.sub("", last_user or "").strip()
        lowered = text.lower()

        # If a tool result is already present, produce the final memo.
        if any(m["role"] == "tool" for m in messages):
            tool_name, payload = self._last_tool_payload(messages)
            return LLMResponse(content=self._final_answer(tool_name, payload))

        state = self._parse_state(messages)
        codes = self._extract_codes(text)
        airports = self._resolve_airports(text, codes)
        region = self._extract_region(text) or state.get("last_region")

        # 0. Reset weights to the baseline defaults ("reset weights to default").
        # The mock passes the explicit baseline weights so ``memory.set_weights``
        # can detect them and clear ``current_weights`` back to the default.
        if self._is_weight_reset(lowered):
            target_region = region or "New England"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="rank_airports_by_region",
                        arguments={
                            "region_or_states": [target_region],
                            "weights": dict(self._DEFAULT_WEIGHTS),
                        },
                    )
                ]
            )

        # 1. Weight / re-ranking follow-up ("double the congestion weight").
        # Relative phrases are applied to the *default baseline* weights, not to
        # the previously stored weights, so repeating the same follow-up does
        # not compound cumulatively (2x, then 4x, then 8x ...).
        if self._is_weight_adjustment(lowered):
            weights = self._adjusted_weights(lowered, None)
            target_region = region or "New England"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="rank_airports_by_region",
                        arguments={
                            "region_or_states": [target_region],
                            "weights": weights,
                        },
                    )
                ]
            )

        # 2. Comparison ("Compare LAX and SNA").
        if "compare" in lowered or " vs " in lowered or "versus" in lowered:
            include_peers = any(
                cue in lowered
                for cue in ("metro", "basin", "peer", "santa ana", "catchment")
            )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="compare_airports",
                        arguments={
                            "airport_codes": (airports or codes)[:5],
                            "include_metro_peers": include_peers,
                        },
                    )
                ]
            )

        # 3. Long-haul / cargo split ("Anchorage long-haul share").
        if any(cue in lowered for cue in ("long", "haul", "cargo", "distance")):
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="analyze_long_haul_share",
                        arguments={"airport_code": (airports or codes or [""])[0]},
                    )
                ]
            )

        # 4. Unmet demand ("SFO unmet demand").
        if any(cue in lowered for cue in ("unmet", "spillover", "demand", "pressure")):
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="estimate_unmet_demand",
                        arguments={"airport_code": (airports or codes or [""])[0]},
                    )
                ]
            )

        # 5. Live status.
        if any(cue in lowered for cue in ("live", "status", "delay", "ground")):
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="mock-1",
                        name="get_live_airport_status",
                        arguments={"airport_codes": airports or codes[:3]},
                    )
                ]
            )

        # Default: region ranking.
        target_region = region or "New England"
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="mock-1",
                    name="rank_airports_by_region",
                    arguments={"region_or_states": [target_region]},
                )
            ]
        )

    # -- final-answer synthesis -------------------------------------------
    @classmethod
    def _last_tool_payload(
        cls, messages: list[dict[str, Any]]
    ) -> tuple[str, dict[str, Any]]:
        for msg in reversed(messages):
            if msg.get("role") == "tool":
                name = msg.get("name") or ""
                try:
                    payload = json.loads(msg.get("content") or "{}")
                except json.JSONDecodeError:
                    payload = {}
                return name, payload
        return "", {}

    @classmethod
    def _final_answer(cls, tool_name: str, payload: dict[str, Any]) -> str:
        lines: list[str] = ["## Direct Takeaway", cls._takeaway(tool_name, payload), ""]
        lines += ["## Key Metrics & Evidence", f"- Source tool: `{tool_name}`."]
        lines += cls._evidence_lines(tool_name, payload)
        lines += ["", "## Bottleneck Diagnosis", cls._bottleneck_line(tool_name, payload)]
        lines += ["", "## Assumptions, Scope & Uncertainty"]
        caveats = list(payload.get("assumptions") or []) + list(
            payload.get("limitations") or []
        )
        lines += [f"- {item}" for item in caveats] or ["- No additional caveats reported."]
        return "\n".join(lines)

    @classmethod
    def _takeaway(cls, tool_name: str, payload: dict[str, Any]) -> str:
        if tool_name == "rank_airports_by_region":
            ranked = payload.get("ranked_airports") or []
            if ranked:
                top = ranked[0]
                return (
                    f"{top['iata']} leads the ranking with an AIAI score of "
                    f"{top['aiai_score']:.1f}/100."
                )
            return "No airports matched the requested region/filter."
        if tool_name == "compare_airports":
            matrix = payload.get("comparison_matrix") or []
            if matrix:
                lead = max(matrix, key=lambda r: r.get("aiai_score") or 0.0)
                return (
                    f"{lead['iata']} carries the higher AIAI score "
                    f"({lead['aiai_score']:.1f}/100) of the compared set."
                )
            return "No comparison data available."
        if tool_name == "analyze_long_haul_share":
            passenger = payload.get("passenger") or {}
            cargo = payload.get("all_cargo") or {}
            return (
                f"{payload.get('airport_code', '')}: "
                f"{passenger.get('long_haul_departures_pct', 0.0):.1f}% passenger long-haul vs "
                f"{cargo.get('long_haul_departures_pct', 0.0):.1f}% all-cargo; "
                f"{payload.get('long_haul_departures_pct', 0.0):.1f}% combined "
                f"(threshold {payload.get('distance_threshold_miles', 0)} mi)."
            )
        if tool_name == "estimate_unmet_demand":
            return (
                f"{payload.get('airport_code', '')} shows an unmet-demand pressure index of "
                f"{payload.get('unmet_demand_pressure_index', 0.0):.1f}/100 "
                f"({payload.get('bottleneck_type', 'mixed')} bottleneck)."
            )
        if tool_name == "get_live_airport_status":
            return (
                "Live FAA/OpenSky status retrieved for the requested airports "
                f"(fetched {payload.get('fetched_at_utc', 'unknown')})."
            )
        return "Analysis complete."

    @classmethod
    def _evidence_lines(cls, tool_name: str, payload: dict[str, Any]) -> list[str]:
        lines: list[str] = []
        if tool_name == "rank_airports_by_region":
            for a in (payload.get("ranked_airports") or [])[:5]:
                lines.append(
                    f"  - {a['iata']}: AIAI {a['aiai_score']:.1f} "
                    f"(demand {a['demand_index']:.0f}, congestion {a['congestion_index']:.0f}, "
                    f"yield {a['yield_potential_index']:.0f}, headroom {a['headroom_index']:.0f}); "
                    f"catalyst: {a['primary_catalyst']}; risk: {a['primary_risk']}"
                )
        elif tool_name == "compare_airports":
            for row in payload.get("comparison_matrix") or []:
                lines.append(
                    f"  - {row['iata']}: AIAI {row['aiai_score']:.1f}, "
                    f"delayed {row.get('delayed_departures_pct')}%, "
                    f"avg delay {row.get('avg_delay_minutes')} min, "
                    f"GDP events {row.get('gdp_events_annual')}"
                )
            for delta in payload.get("congestion_delta") or []:
                lines.append(
                    f"  - congestion delta ({delta['metric']}): "
                    f"{delta['delta']:.2f} {delta['unit']} (higher: {delta['higher_airport']})"
                )
            if payload.get("metro_peers"):
                lines.append(f"  - metro peers: {', '.join(payload['metro_peers'])}")
        elif tool_name == "analyze_long_haul_share":
            passenger = payload.get("passenger") or {}
            cargo = payload.get("all_cargo") or {}
            lines.append(
                f"  - Passenger (F/L): {passenger.get('long_haul_departures_pct', 0.0):.1f}% "
                f"long-haul departures, seats {passenger.get('long_haul_seats_pct')}%"
            )
            lines.append(
                f"  - All-Cargo (G/P): {cargo.get('long_haul_departures_pct', 0.0):.1f}% "
                f"long-haul departures"
            )
            for dest in (payload.get("top_long_haul_destinations") or [])[:5]:
                lines.append(
                    f"  - top long-haul: {dest['dest_iata']} ({dest['dest_country']}) "
                    f"{dest['distance_miles']:.0f} mi, class {dest['service_class']}"
                )
        elif tool_name == "estimate_unmet_demand":
            for factor in payload.get("factors") or []:
                lines.append(
                    f"  - {factor['name']}: {factor['value']} vs US benchmark "
                    f"{factor['us_benchmark']}"
                )
            if payload.get("catchment_airports"):
                lines.append(
                    f"  - catchment spillover peers: {', '.join(payload['catchment_airports'])}"
                )
        elif tool_name == "get_live_airport_status":
            for status in payload.get("statuses") or []:
                lines.append(
                    f"  - {status['iata']}: {status['status']}"
                    + (f" ({status.get('reason')})" if status.get("reason") else "")
                )
        return lines or ["  - No tabular evidence returned."]

    @classmethod
    def _bottleneck_line(cls, tool_name: str, payload: dict[str, Any]) -> str:
        if tool_name == "estimate_unmet_demand":
            return (
                "The proxy model classifies the binding constraint as "
                f"`{payload.get('bottleneck_type', 'mixed')}` "
                "(terminal capacity vs airspace/runway vs regulatory)."
            )
        if tool_name == "compare_airports":
            flagged = [
                row["iata"]
                for row in payload.get("comparison_matrix") or []
                if row.get("noise_curfew_flag") or row.get("runway_constraint_note")
            ]
            if flagged:
                return (
                    f"Regulatory / infrastructure constraints detected for "
                    f"{', '.join(flagged)}; growth is not purely terminal-bound."
                )
            return "No explicit regulatory or runway constraint flags were returned."
        if tool_name == "analyze_long_haul_share":
            code = payload.get("airport_code", "")
            if payload.get("cargo_distortion_warning"):
                return (
                    f"{code}'s long-haul volume is freight-driven: all-cargo (G/P) "
                    "departures dominate the long-haul mix, so passenger-terminal capex "
                    "would target the wrong demand. The binding constraint is freighter "
                    "apron / cargo capacity, not passenger gates."
                )
            return (
                f"{code}'s long-haul mix is passenger-led; the binding constraint is more "
                "likely terminal / gate capacity than freighter apron space."
            )
        if tool_name == "rank_airports_by_region":
            ranked = payload.get("ranked_airports") or []
            if not ranked:
                return "No airports matched the requested region / enplanement filter."
            top = ranked[0]
            total = len(ranked)
            listed = ", ".join(a["iata"] for a in ranked[:5])
            scope = f"Top 5 of {total}: {listed}" if total > 5 else f"all {total}: {listed}"
            return (
                f"{top['iata']} leads the ranking — {top.get('primary_catalyst', 'n/a')}; "
                f"key risk: {top.get('primary_risk', 'n/a')}. "
                f"Ranked airports — {scope}."
            )
        return (
            "Bottleneck diagnosis relies on the congestion and capacity sub-indices "
            "returned by the tool; no figure is estimated outside the tool output."
        )


def get_llm_client() -> LLMClient:
    """Factory returning the configured provider (or the offline mock).

    Resolution order (see :meth:`Settings.resolve_llm`):

    * ``LLM_PROVIDER=auto`` (default) -> first configured key in the order
      Gemini -> OpenAI -> Anthropic.
    * An explicit provider overrides auto-detection.
    * The offline mock is used **only** when no API key is set at all.

    An explicit provider whose key is missing raises
    :class:`LLMConfigurationError` rather than silently downgrading to the mock.
    """
    settings = get_settings()
    provider, model = settings.resolve_llm()

    if provider == "mock":
        logger.info("LLM provider: MockLLMClient (no API key configured)")
        return MockLLMClient()

    if provider == "gemini":
        if not settings.google_api_key:
            raise LLMConfigurationError(
                "LLM_PROVIDER selects Gemini but GOOGLE_API_KEY is empty. "
                "Set GOOGLE_API_KEY or use LLM_PROVIDER=auto/mock."
            )
        logger.info("LLM provider: Google Gemini (model=%s)", model)
        return GoogleGenAIClient()

    if provider == "openai":
        if not settings.openai_api_key:
            raise LLMConfigurationError(
                "LLM_PROVIDER selects OpenAI but OPENAI_API_KEY is empty. "
                "Set OPENAI_API_KEY or use LLM_PROVIDER=auto/mock."
            )
        logger.info("LLM provider: OpenAI (model=%s)", model)
        return OpenAIClient()

    if provider == "anthropic":
        if not settings.anthropic_api_key:
            raise LLMConfigurationError(
                "LLM_PROVIDER selects Anthropic but ANTHROPIC_API_KEY is empty. "
                "Set ANTHROPIC_API_KEY or use LLM_PROVIDER=auto/mock."
            )
        logger.info("LLM provider: Anthropic (model=%s)", model)
        return AnthropicClient()

    # Defensive: resolve_llm only ever returns the four values above.
    logger.warning("Unknown resolved provider %r - using MockLLMClient", provider)
    return MockLLMClient()
