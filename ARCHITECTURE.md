# Architecture — Airport Investment Agent

## 1. Executive Framing & Overview

The Airport Investment Agent is an **investment triage tool for terminal CAPEX**. An
investor asks a natural-language question about US airports; the agent returns a
structured investment memo, machine-readable evidence cards, provenance and a
confidence verdict.

The system is built around one hard rule:

> **The LLM orchestrates and explains; deterministic Python computes every metric.**

The LLM decides *which* tool to call and writes the memo prose. It never computes a
number. Every figure is produced by a pure-Python analytics function, validated by a
Pydantic schema, and traceable to a data source and a set of explicit assumptions.
That separation is what makes the output auditable enough for an investment committee.

```
┌────────────┐   POST /api/chat   ┌───────────────────────────────────────────┐
│  Frontend  │ ─────────────────▶ │  FastAPI  (app/main.py · api/chat.py)      │
│ React+Vite │ ◀───────────────── │  ChatResponse: memo + cards + provenance   │
└────────────┘   structured JSON  └───────────────────┬───────────────────────┘
                                                     │
                                        ┌────────────▼─────────────┐
                                        │  Orchestrator (agent/)    │
                                        │  tool-calling loop ≤ 5    │
                                        │  deterministic metadata   │
                                        └───────┬───────────┬───────┘
                                                │           │
                                 ┌──────────────▼──┐   ┌────▼────────────────┐
                                 │  LLM provider   │   │  Tool registry      │
                                 │ Gemini/OpenAI/  │   │  (Pydantic schemas) │
                                 │ Anthropic/Mock  │   └────┬────────────────┘
                                 └─────────────────┘        │
                                        ┌───────────────────▼───────────────────┐
                                        │  Analytics — 5 deterministic tools    │
                                        │  rank_airports_by_region              │
                                        │  compare_airports                     │
                                        │  analyze_long_haul_share              │
                                        │  estimate_unmet_demand                │
                                        │  get_live_airport_status              │
                                        └───────────────────┬───────────────────┘
                                                            │
                                        ┌───────────────────▼───────────────────┐
                                        │  Data layer — SQLite (4 tables)       │
                                        │  airports · airport_annual_metrics    │
                                        │  route_segments · api_cache           │
                                        │  + FAA NAS XML · OpenSky · BTS SODA   │
                                        └───────────────────────────────────────┘
```

## 2. AIAI Scoring Methodology (4 Sub-Indices)

The **Airport Investment Attractiveness Index (AIAI)** is a 0–100 score computed as a
weighted sum of four nationally-normalised sub-indices:

| Sub-index         | Weight   | Signal                                                    |
|-------------------|----------|-----------------------------------------------------------|
| `demand`          | **0.30** | 0.60·enplanements + 0.40·enplanements YoY % (scale + growth) |
| `congestion`      | **0.30** | ½ delayed-departure share + ½ annual GDP events           |
| `yield_potential` | **0.20** | ½ average domestic fare + ½ load factor                   |
| `headroom`        | **0.20** | *investable* expansion room (gate-utilisation room + runway/gate scale, × regulatory penalty) |

```
AIAI = 100 · clamp( Σ sub_index_i · weight_i )
```

**National min-max normalisation.** Every sub-index is min-max normalised against the
*national* seeded population of **50 US airports**, not against the query subset. A New
England query is therefore scored in a national context rather than artificially
stretched from 0 to 100 — BOS reads as a large hub and ORH as a small one on the same
scale.

**Auto-renormalisation.** Weights are re-normalised to sum to 1.0 in Python
(`normalise_weights`) before scoring. A follow-up such as *"double the congestion
weight"* is passed as a `weights` override to `rank_airports_by_region`; the engine
doubles congestion and renormalises the rest, so the ranking visibly changes with no
code change. Relative phrases ("double", "halve") are applied to the **default baseline**
weights, not to the previously stored weights, so repeating the same follow-up does not
compound cumulatively (2×, then 4×, then 8× …).

**Demand is not just size.** `demand` blends throughput scale (enplanements) with
year-over-year growth, so it is genuinely distinct from raw enplanements rather than a
monotone restatement of hub size.

**Headroom is *investable* room, not raw hub size.** `headroom` combines gate-utilisation
pressure (lower enplanements-per-gate saturation = more physical room) with raw
runway/gate scale, then applies a deterministic regulatory penalty: a noise/curfew cap
(`noise_curfew_flag`) multiplies headroom by **× 0.25** and slot control
(`slot_controlled_flag`) by **× 0.50**. SNA's John Wayne Settlement Agreement therefore
genuinely lowers its investable headroom instead of only changing a text label.

**Cross-card weight consistency.** `compare_airports` accepts the same optional
`weights` override as `rank_airports_by_region`. When a comparison is run alongside a
custom-weighted ranking, the orchestrator passes the same weights so the comparison's
`aiai_score` matches the ranking instead of reverting to the baseline (e.g. showing a
baseline 58.42 below a re-weighted 59.7). This is enforced **in code**: if the LLM omits
`weights` on a `compare_airports` call while the session holds non-default weights, the
orchestrator injects the active weights deterministically.

**Categorical confidence.** Each airport carries a `confidence` of `high | medium | low`,
derived from the fraction of five core metrics present (`enplanements`,
`delayed_departures_pct`, `gdp_events_annual`, `avg_domestic_fare_usd`,
`avg_load_factor_pct`): ≥ 0.8 → high, ≥ 0.5 → medium, else low. Confidence is
deliberately *not* folded into the AIAI — a high score on thin data should be visible as
such.

**Catalyst & risk by weighted contribution.** For each airport the engine computes
`contribution_i = sub_index_i · weight_i`. The **primary catalyst** is the sub-index with
the largest contribution; the **primary risk** is a regulatory flag when present
(`noise_curfew_flag` → "Regulatory noise/curfew cap constrains growth";
`slot_controlled_flag` → "Slot control limits new-entrant capacity"), otherwise the
weakest weighted contribution ("{label} is the weakest factor"). The driver/risk
narrative is therefore a direct function of the weights — re-weighting changes the story,
not just the number.

## 3. The 5 Deterministic Analytics Tools

All five tools are pure Python, return strict Pydantic models, and are registered in
`agent/tool_registry.py` with JSON-schema definitions derived from their request models.

| Tool | What it computes | Domain edge case it solves |
|------|------------------|----------------------------|
| `rank_airports_by_region` | AIAI + 4 sub-indices + catalyst/risk for a region or state list; accepts weight overrides | **Commercial non-hub filtering in New England** — `min_enplanements` (default 250k) drops commercial non-hub airports under 250k enplanements such as ORH so the ranking reflects commercial airports only |
| `compare_airports` | Side-by-side matrix (delays, GDP events, load factor, live status, AIAI), congestion deltas, regulatory flags, metro-basin peers | **SNA noise/curfew settlement cap** — the John Wayne Settlement Agreement caps throughput; the tool adds an explicit assumption/limitation that growth is legally capped, not terminal-bound |
| `analyze_long_haul_share` | Passenger (F/L) vs All-Cargo (G/P) long-haul split, top-5 destinations, cargo-distortion warning | **ANC passenger vs cargo distortion** — freighters route through Anchorage where passenger demand is thin; the tool flags when cargo > 30% of long-haul departures so passenger-terminal capex is not mis-sold |
| `estimate_unmet_demand` | 0–100 Unmet Demand Pressure Index from 4 proxies (seat saturation, fare premium, operational bottleneck, catchment spillover) + bottleneck classification | **SFO 750 ft parallel-runway fog bottleneck** — the closely-spaced 28L/28R constraint is captured, and OAK/SJC spillover is surfaced as a proxy for suppressed demand. Spillover pressure is scaled by the airport's **fare premium over its basin peers**, so the constrained hub (SFO) scores above the cheaper recipient airports (OAK/SJC) rather than below them |
| `get_live_airport_status` | Live FAA NAS status (delays / GDP / ground stops) + optional OpenSky traffic density | **Graceful degradation** — an airport absent from the FAA feed is "Normal Operations", not an error; OpenSky is best-effort with a 4s timeout |

## 4. Data Architecture & Provenance

**Four SQLite tables** (`data/db.py`, seeded idempotently by `data/seed_data.py`):

| Table | Contents |
|-------|----------|
| `airports` | Static reference + regulatory/infrastructure flags (runways, gates, noise/curfew, slot control, runway-constraint note) |
| `airport_annual_metrics` | TTM enplanements, load factor, delayed departures, avg delay, GDP events, avg domestic fare, intl share |
| `route_segments` | T-100 segment rows (origin → dest, distance, service class F/L/G/P, departures, seats, passengers, freight) |
| `api_cache` | TTL cache for the live data clients (key, payload JSON, fetched_at, ttl_seconds) |

The seed contains **50 airports, 50 annual-metric rows and 50 route segments**,
deliberately chosen to exercise every tool: New England (incl. a sub-250k commercial
non-hub), the Greater LA basin (SNA noise-capped), Alaska (ANC cargo split), the SF Bay
Area (SFO runway constraint) and a national spread for meaningful normalisation.

**Live & cached sources:**

- **FAA NAS Status** — XML feed, 5-minute TTL cache; lists only airports with active
  restrictions.
- **OpenSky Network** — REST traffic-density probe, hard 4-second timeout, graceful
  fallback to cached/empty data.
- **BTS T-100 / Airfare** — a curated DOT/BTS-grounded snapshot seeded into SQLite. The
  optional `bts_client.py` (TranStats/SODA) refresh client is **not wired into the runtime
  path**; it exists as a documented hook for a future scheduled ingestion job.

**Provenance modes.** Every tool result carries `DataProvenance` records with a `mode` of
`live`, `cached_snapshot` or `hybrid`, plus an `as_of_date` and a coverage note. The UI
renders these as badges (Live / Cached Snapshot / Hybrid) so a degraded source is always
visible. The orchestrator **deduplicates provenance by `source`**: if the same source
appears as both `live` and `cached_snapshot` within one turn, the `live` record wins and
the duplicate `cached_snapshot` badge is dropped, so the UI never shows the same source
twice with contradictory freshness.

## 5. AI vs Code Boundary & Guardrails

| Concern | Owner | Rationale |
|---------|-------|-----------|
| Choosing which tool to call | **AI** | Natural-language intent is fuzzy; the LLM maps it to a tool. |
| Filling tool arguments (codes, weights) | **AI** | Extracting airports/weights from prose. |
| Computing scores, deltas, shares | **Code** | Must be reproducible and unit-tested. |
| Normalisation & weighting | **Code** | Deterministic, auto-renormalised. |
| Regulatory flags & bottleneck classification | **Code** | Policy logic, not a language task. |
| Writing the Investment Memo prose | **AI** | Summarising structured evidence for a human. |
| Evidence cards, provenance, assumptions, confidence, follow-ups | **Code** | Assembled deterministically by the orchestrator. |

**Structural enforcement.** The tools return Pydantic models; the orchestrator serialises
them and builds `evidence_cards`, `provenance`, `assumptions`, `confidence` and
`suggested_followups` **in Python** — the LLM never emits JSON metadata. The LLM only
(a) calls tools and (b) writes the four-section memo (`Direct Takeaway → Key Metrics &
Evidence → Bottleneck Diagnosis → Assumptions, Scope & Uncertainty`). Because that
structured metadata is assembled in Python from typed tool outputs, the LLM **cannot
fabricate it**; the only numbers it actually authors are the prose figures inside
`answer_markdown`, and those are independently cross-checked against the tool outputs by
the deterministic validator described in Section `8.1` (any ungrounded number triggers a
single corrective retry).

**Non-blocking ambiguity resolution.** Ambiguous prompts (e.g. *"Compare LA and Santa
Ana"*) are resolved immediately with the most probable interpretation (LAX vs SNA,
`include_metro_peers=True`), the scope assumption is stated explicitly, and the
metro-basin expansion is offered as a follow-up — the agent never stalls on a clarifying
question.

## 6. LLM Providers, Runtime Engine & Deployment

**Multi-provider LLM.** The orchestrator talks to a single `LLMClient` protocol with four
implementations, each on its official SDK:

| Provider | SDK | Notes |
|----------|-----|-------|
| `GoogleGenAIClient` | `google-genai` | Gemini; carries the per-part `thought_signature` through history and inlines `$ref`/`$defs` in tool schemas. |
| `OpenAIClient` | `openai` | Thin pass-through (the orchestrator already speaks the OpenAI message/tool shape); strips the Gemini-only `thought_signature` on replay. |
| `AnthropicClient` | `anthropic` | Translates to `system` + `tool_use`/`tool_result` content blocks and back. |
| `MockLLMClient` | — | Deterministic offline client; used only when no API key is set. |

**Selection.** `LLM_PROVIDER=auto` (default) picks the first configured key in the order
Gemini → OpenAI → Anthropic. An explicit `LLM_PROVIDER` overrides auto-detection. The
offline mock is used **only** when no key is set at all. A live API error
(401/404/429/5xx) is **never** silently downgraded to the mock — it raises
`LLMProviderError`, surfaced as a clear banner in the UI (HTTP 502); a misconfiguration
(explicit provider without a key) raises `LLMConfigurationError` (HTTP 503).

**Runtime engine badge.** `GET /api/health` and every `ChatResponse` return
`llm_provider_active` and `llm_model_active`. The UI shows a subtle status pill in the
header (e.g. `Engine: gemini-3.5-flash-lite` or `Offline Mock Mode`).

**Answer formatting.** The system prompt forbids full Markdown data tables inside
`answer_markdown` (structured tables are already rendered in the EvidenceCards) and
forbids LaTeX (plain Unicode such as `→` is used instead). The memo is kept crisp and
executive (target 120–220 words across the four sections), and the agent is instructed to
call only the tools strictly needed for the question.

**Docker packaging.** `docker compose up --build` brings up the whole stack:

- `backend/Dockerfile` — `python:3.12-slim`, installs `pyproject.toml`, runs
  `python -m app.data.seed_data` on start, then `uvicorn app.main:app --host 0.0.0.0
  --port 8000`; exposes `8000`; SQLite persisted in a named volume; healthcheck on
  `/api/health`.
- `frontend/Dockerfile` — multi-stage `node:22-alpine` build → `nginx:alpine` on port
  `80`; `nginx.conf` proxies `/api/` to `http://backend:8000/api/` with
  `proxy_read_timeout 120s`.
- `docker-compose.yml` — exposes the app at <http://localhost:3000>, loads the root
  `.env` optionally (`required: false`) so it works with an API key or zero-config
  offline.

## 7. Key Tradeoffs & 4-Week Production Roadmap

**Candid 24-hour shortcuts:**

- **Curated DOT/BTS-grounded snapshot vs automated TranStats ingestion.** The seed is a
  hand-curated, DOT/BTS-grounded baseline rather than a live TranStats pipeline. It is
  representative and reproducible, but not auto-refreshed.
- **4-factor proxy vs paid O&D data.** Unmet demand is proxied from observable signals; a
  precise estimate needs paid MIDT/Sabre O&D and booking-denial data.
- **In-memory sessions vs Redis.** Sessions are process-local (`memory.py`); a restart
  clears context. Fine for a single instance, trivially swappable for Redis.
- **No CAPEX / land-use GIS layer yet.** The model scores attractiveness and bottlenecks
  but does not yet cost a terminal expansion or check land-use/zoning constraints.

**4-week roadmap to productionise for an investment committee:**

1. **Week 1 — Data pipeline.** Replace the curated snapshot with scheduled
   TranStats/T-100 + DB1B ingestion; add data-quality checks and a refresh audit trail.
2. **Week 2 — Demand ground truth.** Integrate paid O&D (MIDT/Sabre) and booking-denial
   data to replace the unmet-demand proxy; validate against known constrained airports.
3. **Week 3 — CAPEX & scenario layer.** Add a terminal CAPEX / phasing model and a
   land-use/GIS constraint layer; turn the AIAI into a scenario-weighted NPV view.
4. **Week 4 — Hardening & governance.** Move sessions to Redis, add auth/rate-limiting,
   wire observability (latency, cache hit-rate, degraded-source alerts) and freeze a
   versioned scoring methodology for committee sign-off.

## 8. FDE Value-Add: Verification, Caching & Benchmarking

### 8.1 Deterministic Numeric Verification ("Code-as-a-Judge")

The LLM writes the memo prose, but it is not trusted to police its own numbers. After
every turn the orchestrator runs a **pure-Python** validator (`agent/validator.py`) that
cross-checks the numeric literals in `answer_markdown` against the numbers actually
returned by the tools:

- **Grounding set.** Every numeric value in the tool outputs is collected recursively,
  including rounded forms (0/1/2 decimals), integer counts (`len(ranked_airports)`),
  percentage forms (`0.30 → 30`) and million-scale conversions (`20,000,000 → 20`). The
  earlier all-pairs delta expansion was removed: it let ~44% of integers 0–100 pass
  accidentally.
- **Extraction.** Numeric literals are pulled from the memo, ignoring ISO dates
  (`2025-12-31`), markdown list ordinals, aircraft/runway identifiers (`A320`, `28L`) and a
  small set of standard domain constants (`0, 1, 1.0, 100, 250000, 3000, 5, 6, 4, 24`).
  Scale/unit-suffixed numbers (`21M`, `1.5x`, `$2B`, `45min`) are **not** stripped — their
  numeric literals are extracted and validated.
- **Verdict.** `NumericVerification(status, checked_count, ungrounded_numbers, retried)`
  is attached to every `ChatResponse`. `verified` means every figure is traceable;
  `warning` lists the ungrounded figures; `skipped` means no tool ran.

If any figure is ungrounded, the orchestrator performs **at most one retry**, naming the
exact ungrounded numbers and asking the model to rewrite the memo using only tool
outputs, then re-verifies. The retry is skipped for the offline `MockLLMClient` (its memo
is already built from tool numbers). This is a deterministic, zero-cost judge — no second
LLM call is used to grade the first.

### 8.2 Implicit Prefix Caching (and why semantic response caching was skipped)

**Prefix stability.** The `SYSTEM_PROMPT` and the five tool declarations are 100% static
across turns. The dynamic `ACTIVE_STATE: {...}` summary is therefore **not** placed in
`system_instruction`; it is injected as a short trailing context block on the *current
user message*. The system + tools prefix is thus byte-identical on every turn and
eligible for the providers' implicit prefix caching (Gemini / OpenAI / Anthropic all
cache a stable prefix automatically).

**Telemetry.** Each provider client extracts `input_tokens`, `output_tokens` and
`cached_tokens` (default `0`) from the official SDK usage metadata, summed across the
tool-calling steps of a turn. The orchestrator measures wall-clock `latency_ms` and
computes `estimated_cost_usd` from a single centralised per-1M-token pricing table
(`agent/pricing.py`), returning `None` gracefully for an unknown model id. The result is
exposed as `telemetry: ResponseTelemetry` (`latency_ms`, `input_tokens`, `output_tokens`,
`cached_tokens`, `estimated_cost_usd`, `tool_calls_count`) on every `ChatResponse`, and
rendered as a compact Trust & Telemetry line in the UI.

**Why not semantic LLM response caching?** A semantic cache (embedding the question and
returning a near-duplicate prior answer) was **intentionally skipped**. It would (a) risk
serving a stale or subtly wrong memo for a differently-scoped question, (b) break the
"every figure traceable to a tool call in the *current* session" guarantee, and (c) add an
embedding dependency and a vector store for marginal benefit. Implicit *prefix* caching
captures the bulk of the cost/latency win (the large static system + tools prefix) with
zero correctness risk.

### 8.3 Offline Model Price/Quality Benchmark

`backend/evals/benchmark.py` is a standalone CLI that runs six deterministic cases
through the real `Orchestrator` and scores each model objectively:

```bash
cd backend
python -m evals.benchmark --models gemini-3.5-flash-lite,gemini-3.8-flash,gemini-4-carbon,gemini-4-hydrogen,gemini-4-neon
```

It reports **Tool Accuracy**, **Numeric Grounding**, **Memo Compliance**, **Avg Latency**,
**Avg Tokens / Query** and **Est. Cost / 1,000 Queries**, prints a Markdown table to
stdout and writes it to `backend/evals/last_benchmark.md`. It is **not** run during
`pytest` (it lives outside `tests/` and needs live API keys).

To ground model selection in unit economics rather than intuition, we ran the benchmark
across 6 end-to-end scenarios (Q1–Q4, multi-turn weight override, and live FAA status),
measuring tool-calling accuracy, deterministic numeric grounding (`Code-as-a-Judge`),
memo compliance, latency, and estimated cost at December 2026 Standard-tier API rates.

| Model | Tool Accuracy | Numeric Grounding | Memo Compliance | Avg Latency (s) | Avg Tokens / Query | Est. Cost / 1,000 Queries |
|---|---|---|---|---|---|---|
| **gemini-3.5-flash-lite** *(recommended default)* | **100%** | **100%** | **100%** | **2.61** | **6,293** | **~$2.78** |
| gemini-3.8-flash | 100% | 100% | 100% | 13.69 | 7,677 | ~$7.03 |
| gemini-4-hydrogen | 100% | 100% | 100% | 13.54 | 6,760 | ~$9.93 |
| gemini-4-neon | 100% | 100% | 100% | 22.18 | 6,762 | ~$19.87* |
| gemini-4-carbon | 100% | 100% | 100% | 18.30 | 6,731 | ~$26.37* |

*\*`gemini-4-neon` and `gemini-4-carbon` costs are analytically derived from `gemini-4-hydrogen`'s measured token profile using the exact 2.0× and 2.67× Standard-tier rate multipliers (`1 : 5 : 0.05` input/output/cache-read ratios across Gemini 4 tiers) and each model's measured total token count.*

**Architectural Takeaway:** Because every calculation, regulatory flag, and
numeric verification runs in deterministic Python rather than inside the LLM,
analytical accuracy is decoupled from model size. Moving from frontier reasoning
models (`gemini-4-carbon` / `neon`) to `gemini-3.5-flash-lite` cuts latency by
**5.2×–8.5×** (bringing interactive and voice UX under 3 seconds) and reduces
token spend by **3.6×–9.5×** (~$0.0028/query) with **zero loss in tool accuracy
or numeric fidelity**. Heavier models (`gemini-4-hydrogen`, `gpt-6.2-sol`,
`claude-sonnet-5-5`) remain drop-in `.env` overrides when richer narrative
synthesis is desired.
