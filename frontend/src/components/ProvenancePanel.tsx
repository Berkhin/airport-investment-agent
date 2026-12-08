import { useState } from "react";
import type {
  Confidence,
  DataProvenance,
  NumericVerification,
  ResponseTelemetry,
} from "../api/client";

interface Props {
  confidence: Confidence;
  provenance: DataProvenance[];
  assumptions: string[];
  numericVerification: NumericVerification;
  telemetry: ResponseTelemetry;
}

const CONFIDENCE_STYLES: Record<Confidence, string> = {
  high: "bg-emerald-100 text-emerald-800",
  medium: "bg-amber-100 text-amber-800",
  low: "bg-rose-100 text-rose-800",
};

const MODE_LABELS: Record<string, string> = {
  live: "Live",
  cached_snapshot: "Cached Snapshot",
  hybrid: "Hybrid",
};

const MODE_STYLES: Record<string, string> = {
  live: "bg-emerald-100 text-emerald-800",
  cached_snapshot: "bg-amber-100 text-amber-800",
  hybrid: "bg-brand-100 text-brand-700",
};

const NUMERIC_STYLES: Record<string, string> = {
  verified: "bg-emerald-100 text-emerald-800",
  warning: "bg-amber-100 text-amber-800",
  skipped: "bg-slate-100 text-slate-500",
};

const NUMERIC_LABELS: Record<string, string> = {
  verified: "Numeric Check: Verified",
  warning: "Numeric Check: Review flagged figures",
  skipped: "Numeric Check: Skipped",
};

function formatLatency(ms: number): string {
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatTokens(n: number): string {
  return n.toLocaleString("en-US");
}

function formatCost(cost: number | null): string {
  if (cost == null) return "n/a";
  return `~$${cost >= 0.001 ? cost.toFixed(3) : cost.toFixed(4)}`;
}

export default function ProvenancePanel({
  confidence,
  provenance,
  assumptions,
  numericVerification,
  telemetry,
}: Props) {
  const [open, setOpen] = useState(false);

  const telemetryParts = [
    formatLatency(telemetry.latency_ms),
    `${formatTokens(telemetry.input_tokens + telemetry.output_tokens)} tok`,
    formatCost(telemetry.estimated_cost_usd),
  ];
  if (telemetry.cached_tokens > 0) {
    telemetryParts.push(`${formatTokens(telemetry.cached_tokens)} cached`);
  }

  return (
    <div className="mt-2 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded px-2 py-0.5 text-[11px] font-semibold uppercase ${
            CONFIDENCE_STYLES[confidence] ?? "bg-slate-100 text-slate-700"
          }`}
        >
          Confidence: {confidence}
        </span>
        {provenance.map((p, i) => (
          <span
            key={`${p.source}-${i}`}
            className={`rounded px-2 py-0.5 text-[11px] font-medium ${
              MODE_STYLES[p.mode] ?? "bg-slate-100 text-slate-700"
            }`}
            title={p.coverage_note ?? `${p.source} · as of ${p.as_of_date}`}
          >
            {p.source} · {MODE_LABELS[p.mode] ?? p.mode}
          </span>
        ))}
      </div>

      {assumptions.length > 0 && (
        <div>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="flex w-full items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500 hover:text-slate-700"
          >
            <span>Assumptions, Scope & Limitations ({assumptions.length})</span>
            <span>{open ? "▾" : "▸"}</span>
          </button>
          {open && (
            <ul className="mt-2 space-y-1">
              {assumptions.map((a, i) => (
                <li
                  key={i}
                  className="rounded border-l-2 border-slate-300 bg-white px-2 py-1 text-xs text-slate-600"
                >
                  {a}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-2">
        <span
          className={`rounded px-2 py-0.5 text-[11px] font-medium ${
            NUMERIC_STYLES[numericVerification.status] ?? "bg-slate-100 text-slate-500"
          }`}
          title={
            numericVerification.status === "warning"
              ? "These figures could not be traced to a tool output."
              : "Every figure in the memo is traceable to a tool output."
          }
        >
          {NUMERIC_LABELS[numericVerification.status] ?? numericVerification.status}
        </span>
        {numericVerification.status === "warning" &&
          numericVerification.ungrounded_numbers.length > 0 && (
            <span className="text-[11px] text-amber-700">
              {numericVerification.ungrounded_numbers.join(", ")}
            </span>
          )}
        <span
          className="ml-auto font-mono text-[11px] text-slate-400"
          title="Latency · tokens · estimated cost"
        >
          {telemetryParts.join(" · ")}
        </span>
      </div>
    </div>
  );
}
