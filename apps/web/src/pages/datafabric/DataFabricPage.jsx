import React, { useState, useEffect, useCallback } from "react";
import { base44 } from "@/api/base44Client";
import { Database, FolderTree } from "lucide-react";

/* The classifier's own vocabulary (scripts/ops/classify_data.py, docs/security/data-classification-rules.md).
   A class is derived from a rule and can be re-derived, so it is displayed, never chosen here. */
const CLASS_COLOR = {
  restricted: "text-red-400 bg-red-500/10 border-red-500/30",
  regulated: "text-amber-400 bg-amber-500/10 border-amber-500/30",
  confidential: "text-blue-400 bg-blue-500/10 border-blue-500/30",
  internal: "text-slate-300 bg-slate-500/10 border-slate-500/30",
  unclassified: "text-slate-400 bg-slate-500/10 border-slate-600/30",
};

/* What this page shows, and what it deliberately does not.
 *
 * MEASURED 23 Dec 2026. There is no data_sources, data_lakes or data_quality_rules table, and no route that
 * could serve one, so those three sections were three cards saying "not stored here" over counts that could
 * only ever be zero. They are gone rather than left looking merely unsaved.
 *
 * What IS real is data_inventory: one row per table on this platform, with the class a deterministic rule
 * derived, the rule's own rationale, the row and column counts at classification time, and the signals that
 * matched. That is the catalog, so it is what the page renders. */
export default function DataFabricPage() {
  const [catalogs, setCatalogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    const rows = await base44.entities.DataCatalog.list("-created_date", 500).catch(() => null);
    if (rows === null) setError("The data inventory could not be read.");
    setCatalogs(rows || []);
    setLoading(false);
  }, []);

  useEffect(() => { load(); }, [load]);

  const byClass = catalogs.reduce((acc, row) => {
    const key = row.classification || "unclassified";
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});

  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#0a0f1e" }}>
      <p className="text-[11px] text-slate-400 rounded-lg px-3 py-2" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        This is the platform's own data inventory: one row per table, with the class a deterministic rule derived,
        that rule's rationale, and the row and column counts taken when it was classified. Classes are re-derivable,
        not assigned by hand. There is no data source, lake or quality-rule store on this platform, so this page
        does not offer to register one.
      </p>

      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <Database size={24} className="text-cyan-400" />
          <div>
            <h1 className="text-xl font-bold text-white">Data Fabric</h1>
            <p className="text-xs text-slate-500">EDP-046 · Data inventory and classification</p>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="w-8 h-8 border-4 border-t-cyan-500 border-white/10 rounded-full animate-spin mx-auto mt-20" />
      ) : (
        <>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <StatCard icon={FolderTree} label="Classified Tables" value={catalogs.length} accent="#8b5cf6" />
            {["restricted", "regulated", "confidential", "internal"].map((cls) => (
              <StatCard
                key={cls}
                icon={FolderTree}
                label={cls}
                value={byClass[cls] || 0}
                accent={cls === "restricted" ? "#ef4444" : cls === "regulated" ? "#f59e0b" : cls === "confidential" ? "#3b82f6" : "#64748b"}
              />
            ))}
          </div>

          {error && <p className="text-[11px] text-amber-400">{error}</p>}

          <div className="rounded-xl p-4" style={{ background: "#111827", border: "1px solid #1F2937" }}>
            <h2 className="text-sm font-bold text-white mb-3">Classified tables</h2>
            {catalogs.length === 0 ? (
              <div className="text-center py-8">
                <p className="text-xs text-slate-600">
                  No classification has been recorded yet. scripts/ops/classify_data.py writes one row per table.
                </p>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-slate-500 border-b border-slate-800">
                      <th className="text-left py-2 px-3 font-medium">Table</th>
                      <th className="text-left py-2 px-3 font-medium">Class</th>
                      <th className="text-left py-2 px-3 font-medium">Rows</th>
                      <th className="text-left py-2 px-3 font-medium">Columns</th>
                      <th className="text-left py-2 px-3 font-medium">Why this class</th>
                      <th className="text-left py-2 px-3 font-medium">Signals</th>
                      <th className="text-left py-2 px-3 font-medium">Classified</th>
                    </tr>
                  </thead>
                  <tbody>
                    {catalogs.map((row) => (
                      <tr key={row.id} className="border-b border-slate-800/50 hover:bg-white/5">
                        <td className="py-2 px-3 text-white font-mono">{row.name || row.table_name}</td>
                        <td className="py-2 px-3">
                          <span className={`px-2 py-0.5 rounded text-[10px] font-medium border ${CLASS_COLOR[row.classification] || CLASS_COLOR.unclassified}`}>
                            {row.classification || "unclassified"}
                          </span>
                        </td>
                        <td className="py-2 px-3 text-slate-300">{row.row_count ?? "—"}</td>
                        <td className="py-2 px-3 text-slate-300">{row.column_count ?? "—"}</td>
                        <td className="py-2 px-3 text-slate-400 max-w-md">{row.rationale || "—"}</td>
                        <td className="py-2 px-3 text-slate-500 font-mono text-[10px]">
                          {Array.isArray(row.matched_signals) && row.matched_signals.length > 0
                            ? row.matched_signals.join(", ")
                            : "—"}
                        </td>
                        <td className="py-2 px-3 text-slate-500">
                          {row.classified_at ? new Date(row.classified_at).toLocaleDateString("en-GB") : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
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
          <p className="text-[11px] text-slate-500 capitalize">{label}</p>
        </div>
      </div>
    </div>
  );
}
