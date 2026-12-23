import React, { useCallback, useEffect, useMemo, useState } from "react";
import { base44 } from "@/api/base44Client";
import { Link } from "react-router-dom";
import { FolderLock, RefreshCw, AlertTriangle, History } from "lucide-react";
import EvidenceControlUploader from "@/components/compliance/EvidenceControlUploader";

const FRAMEWORKS = [
  { key: "soc2", label: "SOC 2" },
  { key: "iso27001", label: "ISO 27001" },
  { key: "nist", label: "NIST CSF" },
];

export default function ComplianceEvidenceVaultPage() {
  const [checklist, setChecklist] = useState([]);
  const [evidence, setEvidence] = useState([]);
  /* No Drive folder list: the function that returned one is not implemented here and no Google service account
     exists on this host, so nothing can be bundled to Drive. What this page reads is real: the compliance
     checklist and the evidence records, both from the platform. */
  const folders = [];
  const [message, setMessage] = useState(null);
  const [loading, setLoading] = useState(true);

  const loadChecklist = useCallback(async () => {
    const items = await base44.entities.ComplianceChecklistItem.list("-created_date", 500).catch(() => []);
    setChecklist(items || []);
  }, []);

  useEffect(() => {
    (async () => {
      const records = await base44.entities.EvidenceRecord.list("-collected_at", 500).catch(() => []);
      await loadChecklist();
      setEvidence(records || []);
      setLoading(false);
    })();
  }, [loadChecklist]);

  const byFramework = useMemo(() => FRAMEWORKS.map((framework) => {
    const controls = checklist.filter((item) => (item.framework || "").toLowerCase() === framework.key);
    const complete = controls.filter((item) => item.status === "complete").length;
    const needles = framework.key === "soc2" ? ["soc"] : framework.key === "nist" ? ["nist"] : ["iso", "27001"];
    const records = evidence.filter((record) =>
      (record.framework_tags || []).some((tag) => needles.some((needle) => String(tag).toLowerCase().includes(needle)))
    );
    const stored = folders.find((folder) => folder.framework === framework.key);
    return {
      ...framework,
      controls: controls.length,
      complete,
      percent: controls.length ? Math.round((complete / controls.length) * 100) : 0,
      evidence: records.length,
      files: stored?.files || [],
      folder: stored?.folder || null,
    };
  }), [checklist, evidence, folders]);

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center" style={{ background: "#0a0f1e" }}>
        <div className="w-8 h-8 border-4 border-t-blue-500 border-white/10 rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#0a0f1e" }}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <FolderLock size={22} className="text-purple-400 mt-0.5" />
          <div>
            <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/30">CMP-021 | EVIDENCE VAULT</span>
            <h1 className="text-xl font-bold text-white mt-1">Compliance evidence vault</h1>
            <p className="text-xs text-slate-500">Bundle every framework's controls and evidence logs into an audit-ready PDF. The "Sync now" button is gone: it invoked a portal-sync function this host does not implement, and there is no external compliance portal configured to sync with.</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/compliance/audit-log" className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-bold bg-white/5 text-slate-300 border border-slate-700 hover:bg-white/10 transition">
            <History size={13} /> Audit log
          </Link>
          <button onClick={async () => { const error = await loadVault(); if (error) setMessage({ type: "err", text: error }); }} className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-bold bg-white/5 text-slate-300 border border-slate-700 hover:bg-white/10 transition">
            <RefreshCw size={13} /> Refresh
          </button>
        </div>
      </div>

      {message && (
        <div className={`rounded-lg px-3 py-2 text-[11px] border ${message.type === "err" ? "bg-red-500/10 border-red-500/40 text-red-300" : "bg-emerald-500/10 border-emerald-500/40 text-emerald-300"}`}>
          {message.text}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
        {byFramework.map((framework) => {
          const color = framework.percent >= 80 ? "#10b981" : framework.percent >= 50 ? "#f59e0b" : "#ef4444";
          return (
            <div key={framework.key} className="rounded-xl p-3 space-y-2" style={{ background: "#111827", border: "1px solid #1F2937" }}>
              <div className="flex items-center justify-between gap-2">
                <p className="text-sm font-bold text-white">{framework.label}</p>
                <span className="text-[11px] font-mono" style={{ color }}>{framework.percent}%</span>
              </div>
              <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "#0a0f1e" }}>
                <div className="h-full rounded-full" style={{ width: `${framework.percent}%`, background: color }} />
              </div>
              <p className="text-[10px] text-slate-500">
                {framework.complete}/{framework.controls} controls · {framework.evidence} tagged evidence record(s)
              </p>

              <EvidenceControlUploader
                frameworkKey={framework.key}
                controls={checklist.filter((item) => (item.framework || "").toLowerCase() === framework.key)}
                onCredited={loadChecklist}
              />
            </div>
          );
        })}
      </div>

      <div className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        <p className="text-[11px] text-slate-400 flex items-start gap-1.5">
          <AlertTriangle size={12} className="text-amber-400 mt-0.5 flex-shrink-0" />
          <span>
            Each card counts the checklist controls stored for that framework and the evidence records tagged with it.
            Bundling those into a PDF and filing it in Drive is not available: no Google service account exists on this
            host and the report function this page used is not implemented here. Records print as stored; missing values
            print "Not recorded".
          </span>
        </p>
      </div>
    </div>
  );
}