import React from "react";

// The figures inside a generated board pack (scripts/ops/generate_board_reports.py, table board_reports).
//
// WHY THIS IS A LIST AND NOT A CHART: every line here is a number the platform measured, and the reason it
// exists is that the pack could not be checked before. A reader should be able to see the penalty that
// produced the score, and see which fields the pack refused to fill in rather than finding a zero that
// looks like a measurement.
const ROWS = [
  ["open_total", "Open findings"],
  ["critical", "Critical"],
  ["high", "High"],
  ["kev_open", "Listed in CISA KEV"],
  ["high_epss", "EPSS 0.5 or above"],
  ["internet_exposed", "Internet exposed"],
  ["stale", "Open past 30 days"],
  ["new_7d", "New in 7 days"],
  ["resolved_7d", "Resolved in 7 days"],
  ["mean_age_days", "Mean age (days)"],
];

function parseContent(report) {
  // jsonb arrives as an object through the store route; a string is tolerated rather than crashing the panel.
  const raw = report?.report_content;
  if (!raw) return {};
  if (typeof raw === "string") {
    try {
      return JSON.parse(raw);
    } catch {
      return {};
    }
  }
  return raw;
}

export default function BoardReportDetail({ report }) {
  const content = parseContent(report);
  const findings = content.findings || {};
  const compliance = content.compliance || {};
  const unavailable = content.unavailable || {};
  const risk = content.risk || {};

  const penalties = risk.penalties ? Object.entries(risk.penalties).filter(([, v]) => Number(v) > 0) : [];
  const missing = Object.entries(unavailable);

  return (
    <div className="mt-3 pt-3 space-y-2 text-[11px]" style={{ borderTop: "1px solid #1F2937" }}>
      <div className="grid grid-cols-2 gap-x-3 gap-y-1">
        {ROWS.map(([key, label]) => (
          <div key={key} className="flex items-center justify-between">
            <span className="text-slate-500">{label}</span>
            <span className="text-slate-200 font-medium">{findings[key] ?? "—"}</span>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between">
        <span className="text-slate-500">Controls passing / failing</span>
        <span className="text-slate-200 font-medium">
          {compliance.passing ?? "—"} / {compliance.failing ?? "—"}
        </span>
      </div>

      {penalties.length > 0 && (
        <div>
          <p className="text-slate-500 mb-1">Score penalties</p>
          <div className="space-y-0.5">
            {penalties.map(([key, value]) => (
              <div key={key} className="flex items-center justify-between">
                <span className="text-slate-400">{key.replace(/_/g, " ")}</span>
                <span className="text-amber-400">-{value}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {missing.length > 0 && (
        <div>
          <p className="text-slate-500 mb-1">Not measured</p>
          {missing.map(([key, reason]) => (
            <p key={key} className="text-slate-400 leading-snug">
              <span className="text-slate-300 font-medium">{key.replace(/_/g, " ")}:</span> {reason}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
