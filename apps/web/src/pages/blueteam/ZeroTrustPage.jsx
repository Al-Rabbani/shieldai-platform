import React, { useState, useEffect } from "react";
import { base44 } from "@/api/base44Client";

export default function ZeroTrustPage() {
  const [risk, setRisk] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      base44.entities.GlobalRiskScore.list("-calculated_at", 1).catch(() => []),
    ]).then(([r]) => {
      setRisk(r[0] || null);
    }).finally(() => setLoading(false));
  }, []);

  const identityScore = risk?.identity_score ?? null;

  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#0a0f1e" }}>
      <h1 className="text-xl font-bold text-white">🔐 Zero Trust</h1>

      {loading ? (
        <div className="w-8 h-8 border-4 border-t-blue-500 border-white/10 rounded-full animate-spin mx-auto mt-20" />
      ) : (
        <>
          <div className="rounded-xl p-4" style={{ background: "#111827", border: "1px solid #1F2937" }}>
            <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Identity / Zero Trust Score</p>
            <p className="text-4xl font-black mt-2" style={{ color: identityScore == null ? "#64748b" : identityScore < 60 ? "#EF4444" : identityScore < 80 ? "#F59E0B" : "#10B981" }}>
              {identityScore != null ? `${identityScore}/100` : "—"}
            </p>
          </div>

          {/* No zero_trust_policies table exists and no route serves one, so the policy table that used to sit
              here listed nothing forever. The identity score above is real: it is the identity component of the
              platform's own risk calculation. */}
        </>
      )}
    </div>
  );
}