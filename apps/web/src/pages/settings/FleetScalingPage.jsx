import React, { useEffect, useState } from "react";
import { base44 } from "@/api/base44Client";
import { Activity, Cpu, LineChart, Users } from "lucide-react";
import FleetPerformanceTab from "@/components/settings/FleetPerformanceTab";

/* What the fleet actually is, and what it is not.
 *
 * MEASURED 23 Dec 2026. This page used to be a scaling console: a policy form bound to FleetScalingConfig, a Save
 * button, and two buttons invoking gdsFleetAutoscale. None of it could work — there is no fleet_scaling_configs
 * table, no autoscaler process, and no such function on this API — and the buttons were disabled with a reason
 * while the form beneath them still invited edits. A form nobody can save is worse than no form.
 *
 * What is real: the agent registry (names, statuses, concurrency limits) and the task log. That is what remains. */
export default function FleetScalingPage() {
  const [agents, setAgents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("registry");

  useEffect(() => {
    (async () => {
      const rows = await base44.entities.Agent.list("-created_date", 300).catch(() => null);
      if (rows === null) setError("The agent registry could not be read.");
      setAgents(rows || []);
      setLoading(false);
    })();
  }, []);

  const live = agents.filter((agent) => ["active", "idle", "working"].includes(agent.status));
  const burst = agents.filter((agent) => (agent.record_state || "").startsWith("burst"));
  const totalConcurrency = live.reduce((sum, agent) => sum + (Number(agent.max_concurrency) || 0), 0);

  return (
    <div className="space-y-4" style={{ background: "#0a0f1e", minHeight: "100vh" }}>
      <div className="flex items-start gap-3">
        <Activity size={22} className="text-blue-400 mt-0.5" />
        <div>
          <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-blue-500/15 text-blue-300 border border-blue-500/30">FLT-021 | FLEET</span>
          <h1 className="text-xl font-bold text-white mt-1">Agent fleet</h1>
          <p className="text-xs text-slate-500">
            There is no autoscaler on this platform: nothing measures a task backlog and nothing starts or retires an
            agent process, so there is no scaling policy to configure. What this page shows is the registry and the
            task log, read from the platform.
          </p>
        </div>
      </div>

      <div className="inline-flex rounded-lg p-0.5" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        {[
          { key: "registry", label: "Registry", icon: Users },
          { key: "performance", label: "Task volume", icon: LineChart },
        ].map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] font-bold transition ${
              tab === key ? "bg-blue-500/25 text-blue-300" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon size={12} /> {label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="w-6 h-6 border-2 border-t-blue-500 border-white/10 rounded-full animate-spin mx-auto my-16" />
      ) : tab === "performance" ? (
        <FleetPerformanceTab />
      ) : (
        <div className="space-y-3">
          {error && <p className="text-[11px] text-amber-400">{error}</p>}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
            {[
              { label: "Registered agents", value: agents.length, color: "#3b82f6" },
              { label: "Live now", value: live.length, color: "#10b981" },
              { label: "Burst agents", value: burst.length, color: "#a855f7" },
              { label: "Concurrency, live", value: totalConcurrency, color: "#f59e0b" },
            ].map((tile) => (
              <div key={tile.label} className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937", borderLeft: `3px solid ${tile.color}` }}>
                <p className="text-lg font-bold font-mono text-white">{tile.value}</p>
                <p className="text-[10px] text-slate-500">{tile.label}</p>
              </div>
            ))}
          </div>

          <div className="rounded-xl overflow-hidden" style={{ background: "#111827", border: "1px solid #1F2937" }}>
            <div className="px-3 py-2 flex items-center gap-2" style={{ borderBottom: "1px solid #1F2937" }}>
              <Cpu size={13} className="text-blue-400" />
              <p className="text-xs font-bold text-white">Agents ({agents.length})</p>
            </div>
            {agents.length === 0 ? (
              <p className="text-xs text-slate-500 text-center py-8">No agent is registered on this platform.</p>
            ) : (
              <div className="divide-y divide-slate-800">
                {agents.map((agent) => (
                  <div key={agent.id} className="px-3 py-2 flex flex-wrap items-center gap-2">
                    <span className="text-[11px] text-white flex-1 min-w-0 truncate">{agent.display_name || agent.name}</span>
                    <span className="text-[10px] font-mono text-slate-400">concurrency {agent.max_concurrency ?? "—"}</span>
                    <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border ${agent.status === "archived" ? "text-slate-500 border-slate-700" : "text-emerald-300 border-emerald-500/40"}`}>
                      {agent.status}
                    </span>
                    <span className="text-[10px] text-slate-500">
                      {agent.last_heartbeat ? `beat ${new Date(agent.last_heartbeat).toLocaleString("en-GB")}` : "no heartbeat"}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
