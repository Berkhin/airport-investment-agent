import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  health,
  sendChat,
  type ChatResponse,
  type EvidenceCard,
} from "../api/client";
import EvidenceCardView from "./EvidenceCard";
import ProvenancePanel from "./ProvenancePanel";
import VoiceControls from "./VoiceControls";

// The four assignment questions, wired as one-click presets (Q1-Q4). These are
// the EXACT verbatim questions from the assignment brief.
const PRESETS: { label: string; prompt: string }[] = [
  {
    label: "Q1 · New England ranking",
    prompt: "Which airports in New England are strong candidates for terminal expansion?",
  },
  {
    label: "Q2 · LA vs Santa Ana",
    prompt: "Compare LA and Santa Ana airport congestion levels.",
  },
  {
    label: "Q3 · ANC long-haul %",
    prompt: "What is the percentage of long haul flights out of Anchorage airport?",
  },
  {
    label: "Q4 · SFO unmet demand",
    prompt: "What is the unmet flight demand in SFO airport and why?",
  },
];

interface Message {
  role: "user" | "assistant";
  text: string;
  response?: ChatResponse;
  question?: string;
}

interface EngineInfo {
  provider: string;
  model: string;
}

/**
 * Markdown renderer for the investment memo. Uses `react-markdown` + `remark-gfm`
 * so `**bold**`, bullet lists, inline code and GFM tables render cleanly with
 * Tailwind typography styles (replacing the previous regex parser).
 */
function Markdown({ content }: { content: string }) {
  return (
    <div className="space-y-2 text-sm text-slate-700">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ node, ...props }: any) => (
            <h3
              className="pt-2 text-xs font-semibold uppercase tracking-wide text-brand-600"
              {...props}
            />
          ),
          h2: ({ node, ...props }: any) => (
            <h3
              className="pt-2 text-xs font-semibold uppercase tracking-wide text-brand-600"
              {...props}
            />
          ),
          h3: ({ node, ...props }: any) => (
            <h4 className="pt-1 text-xs font-semibold text-slate-700" {...props} />
          ),
          p: ({ node, ...props }: any) => (
            <p className="leading-relaxed" {...props} />
          ),
          ul: ({ node, ...props }: any) => (
            <ul className="list-disc space-y-1 pl-5" {...props} />
          ),
          ol: ({ node, ...props }: any) => (
            <ol className="list-decimal space-y-1 pl-5" {...props} />
          ),
          li: ({ node, ...props }: any) => (
            <li className="text-slate-600" {...props} />
          ),
          strong: ({ node, ...props }: any) => (
            <strong className="font-semibold text-slate-800" {...props} />
          ),
          em: ({ node, ...props }: any) => (
            <em className="italic text-slate-600" {...props} />
          ),
          code: ({ node, ...props }: any) => (
            <code
              className="rounded bg-slate-100 px-1 py-0.5 text-[11px] text-slate-700"
              {...props}
            />
          ),
          a: ({ node, ...props }: any) => (
            <a className="text-brand-600 underline" {...props} />
          ),
          table: ({ node, ...props }: any) => (
            <div className="overflow-x-auto">
              <table className="w-full text-xs" {...props} />
            </div>
          ),
          th: ({ node, ...props }: any) => (
            <th
              className="border-b border-slate-200 py-1 pr-3 text-left font-semibold"
              {...props}
            />
          ),
          td: ({ node, ...props }: any) => (
            <td className="border-b border-slate-100 py-1 pr-3" {...props} />
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

/** Compact, human-readable key-metrics summary for one evidence card. */
function summariseCard(card: EvidenceCard): string[] {
  const d = card.data as any;
  switch (card.card_type) {
    case "ranking_table":
      return (d.ranked_airports ?? []).map(
        (a: any) =>
          `- ${a.iata}: AIAI ${a.aiai_score} (demand ${a.demand_index}, ` +
          `congestion ${a.congestion_index}, yield ${a.yield_potential_index}, ` +
          `headroom ${a.headroom_index})`
      );
    case "comparison_matrix":
      return (d.comparison_matrix ?? []).map(
        (r: any) =>
          `- ${r.iata}: AIAI ${r.aiai_score}, delayed ${r.delayed_departures_pct ?? "—"}%, ` +
          `avg delay ${r.avg_delay_minutes ?? "—"} min, GDP events ${r.gdp_events_annual ?? "—"}`
      );
    case "long_haul_breakdown":
      return [
        `- Passenger (F/L): ${d.passenger?.long_haul_departures_pct ?? 0}% long-haul`,
        `- All-Cargo (G/P): ${d.all_cargo?.long_haul_departures_pct ?? 0}% long-haul`,
      ];
    case "unmet_demand_proxy":
      return [
        `- Pressure index: ${d.unmet_demand_pressure_index} (${d.bottleneck_type})`,
        ...(d.factors ?? []).map(
          (f: any) => `- ${f.name}: ${f.value} vs US ${f.us_benchmark}`
        ),
      ];
    case "live_status":
      return (d.statuses ?? []).map((s: any) => `- ${s.iata}: ${s.status}`);
    default:
      return [];
  }
}

/** Build a clean, self-contained Markdown memo for download. */
function buildMemoMarkdown(msg: Message): string {
  const r = msg.response;
  if (!r) return "";
  const lines: string[] = [];
  lines.push("# Airport Investment Memo");
  lines.push("");
  lines.push(`**Question:** ${msg.question ?? ""}`);
  lines.push("");
  lines.push(`**Engine:** ${r.llm_model_active} (${r.llm_provider_active})`);
  lines.push(`**Confidence:** ${r.confidence}`);
  lines.push("");
  lines.push("## Executive Memo");
  lines.push("");
  lines.push(msg.text);
  lines.push("");
  lines.push("## Key Metrics Summary");
  lines.push("");
  for (const card of r.evidence_cards) {
    lines.push(`### ${card.title}`);
    lines.push("");
    lines.push(...summariseCard(card));
    lines.push("");
  }
  lines.push("## Provenance");
  lines.push("");
  for (const p of r.provenance) {
    lines.push(
      `- **${p.source}** — ${p.mode} (as of ${p.as_of_date})` +
        (p.coverage_note ? ` — ${p.coverage_note}` : "")
    );
  }
  lines.push("");
  lines.push("## Assumptions, Scope & Uncertainty");
  lines.push("");
  for (const a of r.assumptions) {
    lines.push(`- ${a}`);
  }
  lines.push("");
  return lines.join("\n");
}

/** Trigger a browser download of the memo as a `.md` file. */
function downloadMemo(msg: Message) {
  const markdown = buildMemoMarkdown(msg);
  if (!markdown) return;
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `airport-memo-${Date.now()}.md`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

export default function ChatWindow() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [engine, setEngine] = useState<EngineInfo | null>(null);
  const sessionIdRef = useRef<string | undefined>(undefined);

  const lastAnswer = [...messages].reverse().find((m) => m.role === "assistant")?.text;

  // Fetch the active engine once on mount so the header pill is populated even
  // before the first message.
  useEffect(() => {
    health()
      .then((h) =>
        setEngine({ provider: h.llm_provider_active, model: h.llm_model_active })
      )
      .catch(() => {
        /* health is best-effort; the pill falls back to a neutral label */
      });
  }, []);

  // Stable callback so VoiceControls' recognition handlers are never re-bound
  // mid-session (interim + final transcripts are pushed straight into the input).
  const handleTranscript = useCallback((text: string) => {
    setInput(text);
  }, []);

  const submit = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    setError(null);
    setMessages((prev) => [...prev, { role: "user", text: trimmed }]);
    setInput("");
    setLoading(true);

    try {
      const response = await sendChat(trimmed, sessionIdRef.current);
      sessionIdRef.current = response.session_id;
      setEngine({
        provider: response.llm_provider_active,
        model: response.llm_model_active,
      });
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          text: response.answer_markdown,
          response,
          question: trimmed,
        },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  // Clear the conversation and start a fresh backend session.
  const newChat = () => {
    setMessages([]);
    setError(null);
    setInput("");
    sessionIdRef.current = undefined;
  };

  const engineLabel = engine
    ? engine.provider === "mock"
      ? "Offline Mock Mode"
      : `Engine: ${engine.model}`
    : "Engine: …";
  const engineIsMock = engine?.provider === "mock";

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2">
        <span className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
          Investment Analyst
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={newChat}
            disabled={loading}
            className="rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-600 transition hover:border-brand-500 hover:text-brand-600 disabled:opacity-50"
            title="Clear conversation and reset custom weights"
          >
            Reset Session
          </button>
          <span
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              engineIsMock
                ? "bg-slate-100 text-slate-500"
                : "bg-emerald-50 text-emerald-700"
            }`}
            title={
              engine
                ? `Provider: ${engine.provider} · Model: ${engine.model}`
                : "Resolving active engine…"
            }
          >
            {engineLabel}
          </span>
        </div>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-slate-200 p-3">
        {PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            onClick={() => submit(preset.prompt)}
            disabled={loading}
            className="rounded-full border border-brand-100 bg-brand-50 px-3 py-1.5 text-xs font-medium text-brand-700 transition hover:bg-brand-100 disabled:opacity-50"
          >
            {preset.label}
          </button>
        ))}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 && (
          <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-800">
              Airport Investment Agent
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              An investment triage tool for US terminal CAPEX. Ask a question in
              natural language and get a structured investment memo backed by
              deterministic analytics.
            </p>
            <ul className="mt-3 space-y-1.5 text-xs text-slate-600">
              <li>
                • <span className="font-medium text-slate-700">50-airport US dataset</span>{" "}
                plus a live FAA NAS status feed.
              </li>
              <li>
                • <span className="font-medium text-slate-700">4-factor AIAI methodology</span>{" "}
                — demand, congestion, yield potential and headroom, nationally
                normalised.
              </li>
              <li>
                • Every figure is computed in Python and verified — the LLM never
                invents numbers.
              </li>
            </ul>
            <p className="mt-3 text-xs text-slate-400">
              Click one of the four preset questions above to get started.
            </p>
          </div>
        )}

        {messages.map((msg, i) => (
          <div key={i} className="space-y-2">
            <div
              className={`max-w-[85%] rounded-lg px-3 py-2 text-sm ${
                msg.role === "user"
                  ? "ml-auto bg-brand-500 text-white"
                  : "bg-white text-slate-700 shadow-sm"
              }`}
            >
              {msg.role === "assistant" ? <Markdown content={msg.text} /> : msg.text}
            </div>

            {msg.role === "assistant" && msg.response && (
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => downloadMemo(msg)}
                  className="rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-500 transition hover:border-brand-500 hover:text-brand-600"
                  title="Download this memo as a Markdown file"
                >
                  ⤓ Export Memo (.md)
                </button>
              </div>
            )}

            {msg.response && (
              <div className="space-y-2">
                {msg.response.evidence_cards.map((card, j) => (
                  <EvidenceCardView key={j} card={card} />
                ))}

                <ProvenancePanel
                  confidence={msg.response.confidence}
                  provenance={msg.response.provenance}
                  assumptions={msg.response.assumptions}
                  numericVerification={msg.response.numeric_verification}
                  telemetry={msg.response.telemetry}
                />

                {msg.response.suggested_followups.length > 0 && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {msg.response.suggested_followups.map((f, k) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => submit(f)}
                        disabled={loading}
                        className="rounded-full border border-slate-300 bg-white px-3 py-1 text-xs text-slate-600 transition hover:border-brand-500 hover:text-brand-600 disabled:opacity-50"
                      >
                        ↳ {f}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}

        {loading && (
          <div className="max-w-[85%] rounded-lg bg-white px-3 py-2 text-sm text-slate-500 shadow-sm">
            <span className="inline-flex items-center gap-2">
              <span className="h-2 w-2 animate-pulse rounded-full bg-brand-500" />
              Querying aviation data & verifying figures…
            </span>
          </div>
        )}
        {error && (
          <p className="rounded bg-rose-50 p-2 text-sm text-rose-700">{error}</p>
        )}
      </div>

      <div className="border-t border-slate-200 p-3">
        <div className="mb-2 flex items-center justify-between">
          <VoiceControls onTranscript={handleTranscript} speakText={lastAnswer} />
        </div>
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            submit(input);
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="e.g. Compare LAX and SNA"
            className="flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-brand-500"
          />
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-700 disabled:opacity-50"
          >
            Send
          </button>
        </form>
      </div>
    </div>
  );
}
