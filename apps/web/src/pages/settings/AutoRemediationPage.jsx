import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { base44 } from "@/api/base44Client";
import { Switch } from "@/components/ui/switch";
import { BookOpen, Sparkles, Zap } from "lucide-react";

const ASSET_TYPES = [
  { key: "compute", label: "Cloud compute", hint: "EC2, VM instances and autoscaling groups" },
  { key: "container", label: "Containers", hint: "Image tags, base layers and cluster workloads" },
  { key: "serverless", label: "Serverless", hint: "Functions, queues and managed runtimes" },
  { key: "database", label: "Databases", hint: "Managed engines, parameters and exposed snapshots" },
  { key: "storage", label: "Object storage", hint: "Bucket policies, ACLs and public objects" },
  { key: "ai_model", label: "AI models", hint: "Model endpoints, prompt surfaces and guardrails" },
  { key: "api", label: "APIs", hint: "Gateways, contracts and authentication schemes" },
  { key: "repository", label: "Repositories", hint: "Source, dependencies and pipeline secrets" },
  { key: "vm", label: "Virtual machines", hint: "Host patches, agents and installed packages" },
  { key: "cloud", label: "Cloud accounts", hint: "Account baselines, IAM and logging posture" },
  { key: "domain", label: "Domains & DNS", hint: "Certificates, DNS records and brand exposure" },
];

export default function AutoRemediationPage() {
  const [policies, setPolicies] = useState([]);
  const [eligible, setEligible] = useState({});
  const [busyType, setBusyType] = useState(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState(null);

  async function load() {
    // The "eligible now" count is gone: it came from TriagedFinding.aggregate, and no triaged_findings table exists
    // on this platform, so every tile read 0 and looked like a measurement of the estate.
    const rows = await base44.entities.AutoRemediationPolicy.list("-created_date", 50).catch(() => []);
    setPolicies(rows || []);
    setEligible({});
    setLoading(false);
  }

  useEffect(() => { load(); }, []);

  const policyFor = (assetType) => policies.find((policy) => policy.asset_type === assetType);
  // Absence reads OFF. `!== false` drew all eleven types as enabled while no policy existed anywhere, which for an
  // automatic change to the estate is the wrong way to be wrong.
  const isEnabled = (assetType) => policyFor(assetType)?.is_enabled === true;

  async function toggle(assetType, next) {
    setBusyType(assetType);
    setMessage(null);
    const existing = policyFor(assetType);
    try {
      if (existing) {
        await base44.entities.AutoRemediationPolicy.update(existing.id, { is_enabled: next });
        setPolicies((prev) => prev.map((policy) => (policy.id === existing.id ? { ...policy, is_enabled: next } : policy)));
      } else {
        const created = await base44.entities.AutoRemediationPolicy.create({ asset_type: assetType, is_enabled: next });
        setPolicies((prev) => [...prev, created]);
      }
    } catch (error) {
      setMessage(`Could not save ${assetType}: ${error.message}`);
    }
    setBusyType(null);
  }

  const enabledCount = ASSET_TYPES.filter((type) => isEnabled(type.key)).length;
  const totalEligible = Object.values(eligible).reduce((sum, count) => sum + count, 0);

  return (
    <div className="space-y-4" style={{ background: "#0a0f1e", minHeight: "100vh" }}>
      <div className="flex items-start gap-3">
        <Zap size={22} className="text-emerald-400 mt-0.5" />
        <div>
          <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">AUT-014 | AUTO-REMEDIATION</span>
          <h1 className="text-xl font-bold text-white mt-1">Auto-remediation controls</h1>
          <p className="text-xs text-slate-500">Each switch records whether automatic remediation is <span className="text-slate-300">permitted</span> for that asset type. Permission is not automation: nothing on this platform patches a finding without a person asking yet, so an enabled type stores consent the pipeline will require once it has a caller.</p>
        </div>
      </div>

      {message && (
        <div className="rounded-lg px-3 py-2 text-[11px] border bg-red-500/10 border-red-500/40 text-red-300">{message}</div>
      )}

      <div className="grid grid-cols-2 gap-2">
        <div className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937" }}>
          <p className="text-lg font-bold font-mono text-emerald-300">{enabledCount}/{ASSET_TYPES.length}</p>
          <p className="text-[10px] text-slate-500">Asset types permitted</p>
        </div>
        <div className="rounded-xl p-3" style={{ background: "#111827", border: "1px solid #1F2937" }}>
          <p className="text-lg font-bold font-mono text-blue-300">{ASSET_TYPES.length - enabledCount}</p>
          <p className="text-[10px] text-slate-500">Types with no consent recorded</p>
        </div>
      </div>

      {loading ? (
        <div className="w-6 h-6 border-2 border-t-emerald-500 border-white/10 rounded-full animate-spin mx-auto my-16" />
      ) : (
        <div className="rounded-xl overflow-hidden" style={{ background: "#111827", border: "1px solid #1F2937" }}>
          <div className="px-3 py-2 flex items-center gap-2" style={{ borderBottom: "1px solid #1F2937" }}>
            <Sparkles size={13} className="text-emerald-400" />
            <p className="text-xs font-bold text-white">Automatic fixes by asset type</p>
          </div>
          <div className="divide-y divide-slate-800">
            {ASSET_TYPES.map((type) => {
              const on = isEnabled(type.key);
              const count = eligible[type.key] || 0;
              return (
                <div key={type.key} className="px-3 py-2.5 flex items-center gap-3">
                  <div className="flex-1 min-w-0">
                    <p className="text-[11px] font-semibold text-white">{type.label}</p>
                    <p className="text-[10px] text-slate-500 truncate">{type.hint}</p>
                    <p className="text-[10px] mt-0.5">
                      <span className={on ? "text-emerald-300" : "text-slate-500"}>{on ? "permitted · nothing acts on this yet" : "not permitted · manual triage"}</span>
                      <span className="text-slate-600"> · {count ? `${count} eligible` : "no eligible count available"}</span>
                    </p>
                  </div>
                  <Switch
                    checked={on}
                    disabled={busyType === type.key}
                    onCheckedChange={(next) => toggle(type.key, next)}
                    aria-label={`Auto-remediation for ${type.label}`}
                  />
                </div>
              );
            })}
          </div>
          <div className="px-3 py-2 border-t border-slate-800 flex flex-wrap items-center gap-2">
            <p className="text-[10px] text-slate-500 flex-1">
              A policy is a decision, and the reason is stored with it. Automatic execution still requires a caller and an
              asset type on the finding, neither of which exists today.
            </p>
            <Link to="/fix-library" className="flex items-center gap-1 text-[10px] font-bold text-blue-400 hover:text-blue-300">
              <BookOpen size={11} /> Fix Strategy Library
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}