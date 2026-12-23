import React, { useEffect, useMemo, useState } from "react";
import { base44 } from "@/api/base44Client";
import {
  CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

/* Task volume, and only task volume.
 *
 * MEASURED 23 Dec 2026. This tab plotted two series: incoming tasks (real, from copilot_tasks) and average live
 * agent count "recorded by the autoscale runs". There is no fleet_scaling_runs table and no autoscaler, so the
 * second series could only ever be null and the two charts that showed it were a promise the platform cannot keep.
 * The agent-count series, its tile and its chart are gone. What is left is measured. */

const DAY = 86400000;
const WINDOW_DAYS = 14;

function dayKey(value) {
  return new Date(value).toISOString().slice(0, 10);
}

function labelFor(day) {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });
}

export default function FleetPerformanceTab() {
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      const taskRows = await base44.entities.CopilotTask.list("-created_date", 500).catch(() => null);
      if (taskRows === null) setError("The task log could not be read.");
      setTasks(taskRows || []);
      setLoading(false);
    })();
  }, []);

  const series = useMemo(() => {
    const now = Date.now();
    const days = Array.from({ length: WINDOW_DAYS }, (_, index) =>
      new Date(now - (WINDOW_DAYS - 1 - index) * DAY).toISOString().slice(0, 10)
    );
    const tasksByDay = {};
    tasks.forEach((task) => {
      if (!task.created_date) return;
      const key = dayKey(task.created_date);
      tasksByDay[key] = (tasksByDay[key] || 0) + 1;
    });
    return days.map((day) => ({ day, label: labelFor(day), tasks: tasksByDay[day] || 0 }));
  }, [tasks]);

  const peakDay = series.reduce((best, row) => (row.tasks > (best?.tasks || 0) ? row : best), null);
  const total = series.reduce((sum, row) => sum + row.tasks, 0);

  if (loading) {
    return <div className="w-6 h-6 border-2 border-t-blue-500 border-white/10 rounded-full animate-spin mx-auto my-16" />;
  }

  return (
    <div className="space-y-3">
      {error && <p className="text-[11px] text-amber-400">{error}</p>}
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-2">
        {[
          { label: `Tasks, last ${WINDOW_DAYS} days`, value: total, color: "#22c55e" },
          { label: "Busiest day", value: peakDay?.tasks ? `${peakDay.tasks} tasks` : "—", sub: peakDay?.tasks ? peakDay.label : null, color: "#f97316" },
          { label: "Agent-count history", value: "not recorded", color: "#64748b" },
        ].map((tile) => (
          <div key={tile.label} className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937", borderLeft: `3px solid ${tile.color}` }}>
            <p className="text-lg font-bold font-mono text-white">{tile.value}</p>
            <p className="text-[10px] text-slate-500">{tile.label}{tile.sub ? ` · ${tile.sub}` : ""}</p>
          </div>
        ))}
      </div>

      <div className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        <p className="text-xs font-bold text-white mb-1">Task volume</p>
        <p className="text-[10px] text-slate-500 mb-2">
          Incoming tasks per day, from the platform's own task log. There is no agent-count series: nothing on this
          platform records a fleet size over time, because there is no autoscaler to record it.
        </p>
        <div style={{ height: 230 }}>
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={series} margin={{ top: 4, right: 4, left: -22, bottom: 0 }}>
              <CartesianGrid stroke="#1f2937" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="label" tick={{ fill: "#64748b", fontSize: 9 }} interval={1} axisLine={false} tickLine={false} />
              <YAxis tick={{ fill: "#64748b", fontSize: 9 }} axisLine={false} tickLine={false} allowDecimals={false} />
              <Tooltip contentStyle={{ background: "#0a0f1e", border: "1px solid #1F2937", borderRadius: 8, fontSize: 11 }} labelStyle={{ color: "#e2e8f0" }} />
              <Line type="monotone" dataKey="tasks" name="Tasks" stroke="#22c55e" strokeWidth={2} dot={{ r: 2 }} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
