import React, { useState, useEffect, useCallback } from "react";
import { base44 } from "@/api/base44Client";
import { Database, FolderTree, HardDrive, CheckCircle2, Activity } from "lucide-react";

/* Kept for the source card, which renders only if a source store ever exists: data_sources does not, so the
   section currently shows its "not stored here" message instead. */
const TYPE_COLOR = {
  threat_intel: "text-red-400 bg-red-500/10 border-red-500/30",
  cloud_security: "text-blue-400 bg-blue-500/10 border-blue-500/30",
  security_scan: "text-amber-400 bg-amber-500/10 border-amber-500/30",
  code_security: "text-purple-400 bg-purple-500/10 border-purple-500/30",
  database: "text-emerald-400 bg-emerald-500/10 border-emerald-500/30",
  vector_db: "text-cyan-400 bg-cyan-500/10 border-cyan-500/30",
  cache: "text-slate-400 bg-slate-500/10 border-slate-500/30",
};

/* The classifier's own vocabulary (scripts/ops/classify_data.py, docs/security/data-classification-rules.md).
   A class is derived from a rule and can be re-derived, so it is displayed, never chosen here. */
const CLASS_COLOR = {
  restricted: "text-red-400 bg-red-500/10 border-red-500/30",
  regulated: "text-amber-400 bg-amber-500/10 border-amber-500/30",
  confidential: "text-blue-400 bg-blue-500/10 border-blue-500/30",
  internal: "text-slate-300 bg-slate-500/10 border-slate-500/30",
  unclassified: "text-slate-400 bg-slate-500/10 border-slate-600/30",
};

export default function DataFabricPage() {
  const [sources, setSources] = useState([]);
  const [catalogs, setCatalogs] = useState([]);
  const [lakes, setLakes] = useState([]);
  const [rules, setRules] = useState([]);
  const [loading, setLoading] = useState(true);
  /* null means the read failed; [] means the platform holds none. Only the catalog is served today, so this
     distinction is the difference between "nothing registered" and "nothing can be". */
  const [missing, setMissing] = useState({});

  const load = useCallback(async () => {
    setLoading(true);
    const track = (entity, call) => call
      .then((rows) => (Array.isArray(rows) ? rows : []))
      .catch(() => {
        setMissing((current) => ({ ...current, [entity]: true }));
        return [];
      });
    const [s, c, l, r] = await Promise.all([
      track("DataSource", base44.entities.DataSource.list("-created_date", 100)),
      track("DataCatalog", base44.entities.DataCatalog.list("-created_date", 100)),
      track("DataLake", base44.entities.DataLake.list("-created_date", 100)),
      track("DataQualityRule", base44.entities.DataQualityRule.list("-created_date", 100)),
    ]);
    setSources(s); setCatalogs(c); setLakes(l); setRules(r);
    setLoading(false);
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#0a0f1e" }}>
      {/* Stated on the page because the sections would otherwise look merely unsaved. */}
      <p className="text-[11px] text-amber-300/90 rounded-lg px-3 py-2" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        The catalog below is real: it is this platform's own data inventory, one row per table with the class a
        deterministic rule derived and the reason for it. There is no data source, lake or quality-rule store, so
        those three counts are absences rather than measured zeros, and a source cannot be registered from here.
        Ingested security data lives in the platform tables the scanners write to.
      </p>
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <Database size={24} className="text-cyan-400" />
          <div>
            <h1 className="text-xl font-bold text-white">Data Fabric</h1>
            <p className="text-xs text-slate-500">EDP-046 · Unified data ingestion and management</p>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="w-8 h-8 border-4 border-t-cyan-500 border-white/10 rounded-full animate-spin mx-auto mt-20" />
      ) : (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <StatCard icon={Activity} label={missing.DataSource ? "Data Sources (not stored here)" : "Data Sources"} value={missing.DataSource ? "—" : sources.length} accent="#06b6d4" />
            <StatCard icon={FolderTree} label="Classified Tables" value={missing.DataCatalog ? "—" : catalogs.length} accent="#8b5cf6" />
            <StatCard icon={HardDrive} label={missing.DataLake ? "Data Lakes (not stored here)" : "Data Lakes"} value={missing.DataLake ? "—" : lakes.length} accent="#10b981" />
            <StatCard icon={CheckCircle2} label={missing.DataQualityRule ? "Quality Rules (not stored here)" : "Quality Rules"} value={missing.DataQualityRule ? "—" : rules.length} accent="#f59e0b" />
          </div>

          <Section title="Data Sources" icon={Activity}>
            {missing.DataSource ? <Empty msg="Data sources are not stored on this platform: there is no data_sources table, so nothing can be registered." />
            : sources.length === 0 ? <Empty msg="No data sources registered" /> : (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                {sources.map(s => (
                  <div key={s.id} className="rounded-lg p-3" style={{ background: "#0a0f1e", border: "1px solid #1F2937" }}>
                    <div className="flex items-center justify-between mb-2">
                      <p className="text-sm font-semibold text-white truncate">{s.name}</p>
                      <span className={`px-2 py-0.5 rounded text-[10px] font-medium border ${TYPE_COLOR[s.source_type] || ""}`}>{s.source_type?.replace(/_/g, " ")}</span>
                    </div>
                    <div className="space-y-1 text-[11px] text-slate-500">
                      <div className="flex justify-between"><span>Protocol:</span><span className="text-slate-300 font-mono">{s.protocol || "—"}</span></div>
                      <div className="flex justify-between"><span>Endpoint:</span><span className="text-slate-300 font-mono">{s.last_event_at ? "••••••••" : "—"}</span></div>
                      <div className="flex justify-between"><span>Auth:</span><span className="text-slate-300">{s.tags?.[1] || "api_key"}</span></div>
                      <div className="flex justify-between"><span>Classification:</span><span className={`font-medium ${CLASS_COLOR[s.data_classification] || "text-slate-400"}`}>{s.data_classification}</span></div>
                      <div className="flex justify-between"><span>Retention:</span><span className="text-slate-300">{s.retention_days || 90} days</span></div>
                      <div className="flex justify-between"><span>Status:</span><span className={s.is_active ? "text-emerald-400" : "text-red-400"}>{s.is_active ? "● Active" : "○ Inactive"}</span></div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Section>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Section title="Data Catalog — classified tables" icon={FolderTree}>
              {missing.DataCatalog ? <Empty msg="The data inventory could not be read." />
              : catalogs.length === 0 ? <Empty msg="No table has been classified yet. scripts/ops/classify_data.py writes this inventory." /> : (
                <div className="space-y-2">
                  {catalogs.map(c => (
                    <div key={c.id} className="rounded-lg p-3" style={{ background: "#0a0f1e", border: "1px solid #1F2937" }}>
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <p className="text-sm font-semibold text-white font-mono truncate">{c.name}</p>
                        <span className={`text-[10px] px-2 py-0.5 rounded border flex-shrink-0 ${CLASS_COLOR[c.classification] || CLASS_COLOR.unclassified}`}>{c.classification}</span>
                      </div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-500">
                        <span>Rows: <span className="text-white font-medium">{c.row_count ?? "—"}</span></span>
                        <span>Columns: <span className="text-white font-medium">{c.column_count ?? "—"}</span></span>
                        <span>{c.classified_at ? new Date(c.classified_at).toLocaleString("en-GB") : "never classified"}</span>
                      </div>
                      {c.rationale && <p className="text-[10px] text-slate-600 mt-1">{c.rationale}</p>}
                      {(c.matched_signals || []).length > 0 && (
                        <div className="flex flex-wrap gap-1 mt-1">
                          {c.matched_signals.map((signal) => (
                            <span key={signal} className="text-[9px] px-1.5 py-0.5 rounded bg-white/5 text-slate-400 font-mono">{signal}</span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </Section>

            <Section title="Data Lakes" icon={HardDrive}>
              {missing.DataLake ? <Empty msg="Data lakes are not stored on this platform." />
              : lakes.length === 0 ? <Empty msg="No data lakes configured" /> : (
                <div className="space-y-2">
                  {lakes.map(l => (
                    <div key={l.id} className="rounded-lg p-3" style={{ background: "#0a0f1e", border: "1px solid #1F2937" }}>
                      <div className="flex items-center justify-between mb-1">
                        <p className="text-sm font-semibold text-white">{l.name}</p>
                        <span className={`text-[10px] px-2 py-0.5 rounded ${l.status === "active" ? "bg-emerald-500/10 text-emerald-400" : "bg-amber-500/10 text-amber-400"}`}>{l.status}</span>
                      </div>
                      <div className="flex items-center gap-4 text-[11px] text-slate-500">
                        <span>Backend: <span className="text-slate-300 font-mono">{l.storage_backend}</span></span>
                        <span>Type: <span className="text-slate-300">{l.lake_type}</span></span>
                        <span>Datasets: <span className="text-white font-medium">{l.dataset_count || 0}</span></span>
                        <span className={l.encryption_enabled ? "text-emerald-400" : "text-red-400"}>{l.encryption_enabled ? "🔒 Encrypted" : "⚠ No encryption"}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Section>
          </div>

          <Section title="Data Quality Rules" icon={CheckCircle2}>
            {missing.DataQualityRule ? <Empty msg="Data quality rules are not stored on this platform." />
            : rules.length === 0 ? <Empty msg="No quality rules configured" /> : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-slate-500 border-b border-slate-800">
                      <th className="text-left py-2 px-3 font-medium">Rule Name</th>
                      <th className="text-left py-2 px-3 font-medium">Type</th>
                      <th className="text-left py-2 px-3 font-medium">Field</th>
                      <th className="text-left py-2 px-3 font-medium">Condition</th>
                      <th className="text-left py-2 px-3 font-medium">Threshold</th>
                      <th className="text-left py-2 px-3 font-medium">Last Score</th>
                      <th className="text-left py-2 px-3 font-medium">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rules.map(r => (
                      <tr key={r.id} className="border-b border-slate-800/50 hover:bg-white/5">
                        <td className="py-2 px-3 text-white font-medium">{r.name}</td>
                        <td className="py-2 px-3 text-slate-400">{r.rule_type}</td>
                        <td className="py-2 px-3 text-slate-400">{r.field || "—"}</td>
                        <td className="py-2 px-3 text-slate-400">{r.condition || "—"}</td>
                        <td className="py-2 px-3 text-slate-300">{r.threshold_pct ? `${r.threshold_pct}%` : "—"}</td>
                        <td className="py-2 px-3">
                          {r.last_score != null && (
                            <span className={r.last_score >= (r.threshold_pct || 0) ? "text-emerald-400 font-medium" : "text-red-400 font-medium"}>{r.last_score}%</span>
                          )}
                        </td>
                        <td className="py-2 px-3">
                          <span className={`text-[10px] font-medium px-2 py-0.5 rounded ${r.status === "passing" ? "bg-emerald-500/10 text-emerald-400" : r.status === "failing" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{r.status}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>
        </>
      )}
    </div>
  );
}

function StatCard({ icon: Icon, label, value, accent }) {
  return (
    <div className="rounded-xl p-4" style={{ background: "#111827", border: "1px solid #1F2937", borderLeft: `3px solid ${accent}` }}>
      <div className="flex items-center gap-3">
        <Icon size={20} style={{ color: accent }} />
        <div>
          <p className="text-2xl font-bold text-white">{value}</p>
          <p className="text-[11px] text-slate-500">{label}</p>
        </div>
      </div>
    </div>
  );
}

function Section({ title, icon: Icon, children }) {
  return (
    <div className="rounded-xl p-4" style={{ background: "#111827", border: "1px solid #1F2937" }}>
      <div className="flex items-center gap-2 mb-3">
        <Icon size={16} className="text-slate-400" />
        <h2 className="text-sm font-bold text-white">{title}</h2>
      </div>
      {children}
    </div>
  );
}

function Empty({ msg }) {
  return <div className="text-center py-8"><p className="text-xs text-slate-600">{msg}</p></div>;
}