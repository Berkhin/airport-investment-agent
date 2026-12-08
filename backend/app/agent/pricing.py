"""Centralised per-1M-token pricing table for cost telemetry.

A single, small table maps a model id to its USD price per 1,000,000 tokens for
input, output and cached (cache-read) input. :func:`estimate_cost_usd` returns
``None`` gracefully when a model id is not in the table, so an unknown model
never breaks a response - it simply reports no cost estimate.

Prices are illustrative list prices (USD / 1M tokens) and are intentionally easy
to update in one place.
"""
from __future__ import annotations

# model_id -> {"input": usd/1M, "output": usd/1M, "cached": usd/1M}
# Official Standard-tier API rates (USD per 1M tokens) as of December 2026
# cached = prompt/context cache read (hit) rate
PRICING: dict[str, dict[str, float]] = {
    # Google Gemini (aistudio.google.com/docs/pricing)
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cached": 0.03},
    "gemini-3.6-flash":      {"input": 0.75, "output": 3.75, "cached": 0.075},  # promo through 2026-12-31
    "gemini-3.8-flash":      {"input": 0.75, "output": 3.75, "cached": 0.075},  # promo through 2026-12-31
    "gemini-4-hydrogen":     {"input": 1.50, "output": 7.50, "cached": 0.075},
    "gemini-4-neon":         {"input": 3.00, "output": 15.00, "cached": 0.15},  # fixed: was 0.015
    "gemini-4-carbon":       {"input": 4.00, "output": 20.00, "cached": 0.20},
    "gemini-4-argon":        {"input": 4.00, "output": 20.00, "cached": 0.20},

    # OpenAI (developers.openai.com/api/docs/pricing — Standard tier, short context)
    "gpt-6-luna":            {"input": 0.10, "output": 0.50, "cached": 0.01},
    "gpt-6.1-terra":         {"input": 1.00, "output": 5.00, "cached": 0.05},
    "gpt-6.1-sol":           {"input": 2.00, "output": 10.00, "cached": 0.10},
    "gpt-6.2-sol":           {"input": 2.00, "output": 10.00, "cached": 0.10},
    "gpt-6.2-astra":         {"input": 8.00, "output": 40.00, "cached": 0.40},

    # Anthropic Claude (platform.claude.com/docs/en/about-claude/pricing — Standard tier)
    "claude-haiku-5-5":      {"input": 0.10, "output": 0.50, "cached": 0.01},   # <=100k input tokens
    "claude-sonnet-5-5":     {"input": 2.00, "output": 10.00, "cached": 0.10},
    "claude-opus-5-5":       {"input": 4.00, "output": 20.00, "cached": 0.20},
    "claude-fable-5-2":      {"input": 8.00, "output": 40.00, "cached": 0.20},
}


def estimate_cost_usd(
    model: str | None,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float | None:
    """Estimate the USD cost of a turn, or ``None`` if the model is unknown.

    Cached input tokens are billed at the (cheaper) cached rate; the remaining
    input tokens at the standard input rate; output tokens at the output rate.
    """
    if not model:
        return None
    rates = PRICING.get(model)
    if rates is None:
        return None

    cached = max(0, min(cached_tokens, input_tokens))
    billable_input = max(0, input_tokens - cached)
    cached_rate = rates.get("cached", rates["input"])

    cost = (
        billable_input * rates["input"]
        + cached * cached_rate
        + output_tokens * rates["output"]
    ) / 1_000_000.0
    return round(cost, 6)
