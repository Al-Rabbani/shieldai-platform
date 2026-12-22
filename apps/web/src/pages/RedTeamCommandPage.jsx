import React, { useState, useEffect, useCallback } from "react";
import { base44 } from "@/api/base44Client";
import OffensiveMetricsRow from "@/components/redteam/OffensiveMetricsRow";
import HermesCapabilityTiles from "@/components/redteam/HermesCapabilityTiles";
import AssessmentsTable from "@/components/redteam/AssessmentsTable";
import RedTeamAdvisorPanel from "@/components/redteam/RedTeamAdvisorPanel";
import RedTeamEvidenceBasis from "@/components/redteam/RedTeamEvidenceBasis";

export default function RedTeamCommandPage() {
  const [loading, setLoading] = useState(true);
  const [risk, setRisk] = useState(null);
  const [campaigns, setCampaigns] = useState([]);
  const [attackFindings, setAttackFindings] = useState([]);
  const [attackPaths, setAttackPaths] = useState([]);
  const [simulations, setSimulations] = useState([]);
  const [overview, setOverview] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    const [riskList, camp, findings, paths, sims] = await Promise.all([
      base44.entities.GlobalRiskScore.list("-calculated_at", 1).catch(() => []),
      base44.entities.PentestCampaign.list("-created_date", 10).catch(() => []),
      /* null, not []: an unreadable list and a list of zero findings are different facts, and this page
         reports the count. */
      base44.entities.AttackFinding.list("-detected_at", 200).catch(() => null),
      base44.entities.CloudAttackPath.list("-detected_at", 30).catch(() => []),
      base44.entities.AttackSimulation.list("-started_at", 10).catch(() => []),
    ]);
    setRisk(riskList[0] || null);
    setCampaigns(camp);
    setAttackFindings(findings);
    setAttackPaths(paths);
    setSimulations(sims);
    setLoading(false);
  }, []);

  useEffect(() => { load(); }, [load]);

  const activeAssessments = campaigns.filter(c => c.status === "active").length;
  /* `exploited` is null on every attack finding: nuclei and sqlmap confirm a signature or an injection
     response, they do not establish that anything was exploited, and no exploitation-validation record exists
     here. So "validated" is unmeasured, not zero. "Pending" counts the findings still sitting in EDP-007's
     pre-decision states, which the route derives from the lifecycle rather than from the word "in_review" -
     a status that exists in no lifecycle on this platform and so could only ever count 0. */
  const findingRows = attackFindings || [];
  const exploitsPending = attackFindings === null ? null : findingRows.filter(f => f.pending_validation === true).length;
  const attackFindingsTotal = attackFindings === null ? null : findingRows.length;

  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#0a0f1e" }}>
      <div className="flex items-center gap-3 flex-wrap">
        <h1 className="text-xl font-bold text-white">🔴 Red Team Command</h1>
        <span className="text-[10px] text-slate-500 uppercase tracking-widest">Hermes Offensive Security Engine — AI-Powered Continuous Security Testing</span>
      </div>

      {loading ? (
        <div className="w-8 h-8 border-4 border-t-red-500 border-white/10 rounded-full animate-spin mx-auto mt-20" />
      ) : (
        <>
          <RedTeamEvidenceBasis onLoad={setOverview} />
          {/* Counts come from stores that exist. attackPaths is null because no attack-path store is served here,
              exploitsValidated is null because exploitation is never validated on this platform, and MITRE coverage
              is not measured at all - a hardcoded 43% used to sit in that tile. */}
          <OffensiveMetricsRow
            attackSurfaceScore={risk?.cloud_score}
            activeAssessments={overview ? overview.engagements_total : null}
            attackPaths={null}
            exploitsValidated={null}
            mitreCoverage={null}
          />

          <HermesCapabilityTiles
            activeScans={overview ? overview.authorizations_total : null}
            pathsMapped={null}
            exploitsPending={exploitsPending}
            simsRun={simulations.length}
            findingsProduced={attackFindingsTotal}
          />

          <AssessmentsTable campaigns={campaigns} />

          <RedTeamAdvisorPanel />
        </>
      )}
    </div>
  );
}