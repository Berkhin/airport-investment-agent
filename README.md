# Airport Investment Agent

A tool-calling agent that evaluates US airports as investment targets. The LLM
orchestrates and explains; a **deterministic Python analytics layer** produces every
number. Each result ships with evidence cards, provenance badges and explicit
assumptions.

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the design doc (AIAI methodology, AI-vs-Code
boundary, tradeoffs).

## Features

- **AIAI** (Airport Investment Attractiveness Index, 0–100) from four
  nationally-normalised sub-indices (demand = scale + YoY growth, congestion, yield
  potential, headroom = *investable* expansion room with a regulatory penalty for
  noise/curfew and slot-controlled airports), with a per-airport catalyst/risk and a
  categorical confidence.
- **Comparison** with metro-basin grouping and regulatory flags (noise/curfew caps, slot
  control, runway constraints). Accepts the same custom weights as the ranking so AIAI
  scores stay consistent across cards.
- **Long-haul analysis** with a passenger (F/L) vs all-cargo (G/P) split and a
  cargo-distortion warning.
- **Unmet-demand proxy** (4-factor pressure index) with catchment spillover to nearby
  airports, scaled by the airport's fare premium over its basin peers so the constrained
  hub scores above the cheaper recipient airports.
- **Live status** from the FAA NAS feed (+ optional OpenSky traffic density).
- **Provenance & assumptions** surfaced on every figure (Live / Cached Snapshot / Hybrid),
  deduplicated by source.
- **Multi-provider LLM** with auto-detection: Google Gemini, OpenAI or Anthropic — or a
  fully offline mock when no key is set. The active engine is shown as a status pill in
  the header.
- **Voice I/O** via the Web Speech API (click-to-toggle microphone input + read-aloud).
- **Markdown** answers rendered with `react-markdown` + `remark-gfm` (bold, lists, inline
  code, GFM tables).
- **Deterministic Numeric Verification (Code-as-a-Judge)** — every numeric literal in the
  memo prose is cross-checked against the actual tool outputs by a pure-Python validator;
  ungrounded figures trigger a single corrective retry. No second LLM call is used to grade
  the first.
- **Implicit Prefix Caching & Cost/Latency Telemetry** — a byte-stable system + tools prefix
  is eligible for provider-side prefix caching, and every response carries `latency_ms`,
  input/output/`cached_tokens` and an `estimated_cost_usd` estimate.
- **One-click Export Memo (.md)** — the current investment memo can be downloaded as a
  Markdown file straight from the UI.
- **Offline Model Benchmark (`evals/benchmark.py`)** — a standalone CLI scores candidate
  models on tool accuracy, numeric grounding, memo compliance, latency and cost per 1,000
  queries, writing a Markdown report to `backend/evals/last_benchmark.md`.

## Quick start (Docker — recommended)

```bash
# Optional: configure a provider (see "1-key setup" below). Without a .env the
# stack runs fully offline with the mock engine.
cp .env.example .env

docker compose up --build
```

Then open <http://localhost:3000>. nginx serves the SPA and proxies `/api/` to the
backend; SQLite is persisted in a named volume.

## Quick start (local dev, 2 commands)

```bash
# 1) Backend — installs deps, seeds SQLite, starts FastAPI on :8000
cd backend && python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]" && python -m app.data.seed_data && uvicorn app.main:app --reload

# 2) Frontend — installs deps and starts Vite on :5173
cd frontend && npm install && npm run dev
```

Then open <http://localhost:5173>. The Vite dev server proxies `/api` to the backend, so
no extra configuration is needed.

> The backend also seeds the database automatically on startup, so the explicit
> `seed_data.py` step is optional — it is included for clarity.

## 1-key setup (pick one provider)

Copy `.env.example` to `.env` and set **one** key. `LLM_PROVIDER=auto` (the default)
detects it automatically.

| Provider | Set this | Optional model override |
|----------|----------|-------------------------|
| **Google Gemini** | `GOOGLE_API_KEY=...` | `GOOGLE_MODEL=gemini-3.5-flash-lite` |
| **OpenAI** | `OPENAI_API_KEY=...` | `OPENAI_MODEL=gpt-6.2-sol` |
| **Anthropic** | `ANTHROPIC_API_KEY=...` | `ANTHROPIC_MODEL=claude-sonnet-5-5` |

Auto-detection order: **Gemini → OpenAI → Anthropic**. The offline `MockLLMClient` is used
**only** when no key is set at all. A live API error (401/404/429/5xx) is never silently
downgraded to the mock — it is surfaced as a clear banner in the UI.

To force a specific engine, set `LLM_PROVIDER=google|gemini|openai|anthropic|mock`.

## Configuration

Copy `.env.example` to `.env` in the project root and fill in what you need:

```bash
cp .env.example .env
```

| Variable | Purpose | Default |
|----------|---------|---------|
| `LLM_PROVIDER` | `auto` \| `google` \| `gemini` \| `openai` \| `anthropic` \| `mock` | `auto` |
| `GOOGLE_API_KEY` | Enables the Google GenAI client | _(empty)_ |
| `GOOGLE_MODEL` | Google GenAI model id | `gemini-3.5-flash-lite` |
| `OPENAI_API_KEY` | Enables the OpenAI client | _(empty)_ |
| `OPENAI_MODEL` | OpenAI model id | `gpt-6.2-sol` |
| `ANTHROPIC_API_KEY` | Enables the Anthropic client | _(empty)_ |
| `ANTHROPIC_MODEL` | Anthropic model id | `claude-sonnet-5-5` |
| `MAX_AGENT_STEPS` | Tool-calling loop cap | `5` |
| `LLM_TIMEOUT_SECONDS` | LLM request timeout (seconds) | `60` |
| `LLM_TEMPERATURE` | LLM sampling temperature | `0.2` |
| `WEIGHT_DEMAND` | Default AIAI demand sub-index weight (read by `ScoringWeights`) | `0.30` |
| `WEIGHT_CONGESTION` | Default AIAI congestion sub-index weight | `0.30` |
| `WEIGHT_YIELD_POTENTIAL` | Default AIAI yield-potential sub-index weight | `0.20` |
| `WEIGHT_HEADROOM` | Default AIAI headroom sub-index weight | `0.20` |
| `FAA_CACHE_TTL` / `OPENSKY_CACHE_TTL` / `BTS_CACHE_TTL` | Cache TTLs (seconds) | `300` / `900` / `86400` |
| `DATABASE_PATH` | SQLite file location | `./data/aviation.db` |
| `CORS_ORIGINS` | Comma-separated allowed origins | `http://localhost:5173,http://127.0.0.1:5173` |

With no API key set, the app uses `MockLLMClient` and still returns real analytics —
ideal for demos and CI.

## API

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/chat` | Run the agent for a user message. |
| `GET` | `/api/airports` | List the seeded airport catalogue. |
| `GET` | `/api/health` | Liveness probe + active engine (`llm_provider_active`, `llm_model_active`). |

Example:

```bash
curl -s localhost:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"message": "Compare LAX and SNA"}' | jq
```

## Tests

```bash
cd backend && source .venv/bin/activate && pytest
```

**45 tests across 8 modules**, run against a throwaway SQLite database seeded by
`conftest.py`:

- `test_config.py` — CORS parsing (comma-separated + JSON) and the `GOOGLE_API_KEY` provider.
- `test_scoring.py` — Q1 (New England ranking) + weight re-normalisation.
- `test_comparison.py` — Q2 (LAX vs SNA) + noise/curfew cap + unknown-IATA warning.
- `test_long_haul.py` — Q3 (ANC) passenger vs all-cargo split.
- `test_unmet_demand.py` — Q4 (SFO) proxy metrics + spillover direction (SFO > OAK).
- `test_faa_client.py` — the real FAA NAS XML parser (GDP / Ground Stop / Arrival-Departure
  / Closure) and the `unavailable` degradation path.
- `test_chat_api.py` — the `POST /api/chat` contract for the four verbatim questions, the
  live-status card and a multi-turn re-weighting follow-up.
- `test_validator.py` — deterministic numeric verification (`Code-as-a-Judge`): grounded
  figures, ungrounded figures, scale/unit-suffix extraction, the single corrective retry
  and the `skipped` case.

## Project layout

```
airport-investment-agent/
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI entrypoint, CORS, lifecycle
│   │   ├── config.py          # Pydantic Settings + LLM auto-detection
│   │   ├── api/chat.py        # /api/chat, /api/airports, /api/health
│   │   ├── agent/             # llm_client, orchestrator, memory, prompts, tool_registry, validator, pricing
│   │   ├── analytics/         # schemas, scoring, comparison, long_haul, unmet_demand, live_status
│   │   └── data/              # db, faa_client, opensky_client, bts_client, seed_data
│   ├── evals/                 # benchmark.py (offline model price/quality benchmark)
│   ├── tests/                 # test_scoring / comparison / long_haul / unmet_demand / chat_api / validator
│   ├── Dockerfile
│   └── pyproject.toml
├── frontend/                  # React + Vite + Tailwind
│   ├── src/
│   │   ├── components/        # ChatWindow, EvidenceCard, ProvenancePanel, VoiceControls
│   │   └── api/client.ts
│   ├── Dockerfile
│   └── nginx.conf
├── docker-compose.yml
├── ARCHITECTURE.md
├── .env.example
└── README.md
```

## Preset questions

The UI ships four preset buttons that send the **exact verbatim questions** from the brief:

1. **Q1** — "Which airports in New England are strong candidates for terminal expansion?"
2. **Q2** — "Compare LA and Santa Ana airport congestion levels."
3. **Q3** — "What is the percentage of long haul flights out of Anchorage airport?"
4. **Q4** — "What is the unmet flight demand in SFO airport and why?"
