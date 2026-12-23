import React, { useState, useEffect } from "react";
import { base44 } from "@/api/base44Client";
import { DashboardPage, SectionCard, StatusBadge, LoadingSpinner, EmptyState } from "@/components/dashboards/DashboardShared";
import { Building2, Users, UserCog } from "lucide-react";

export default function OrganizationManagementPage() {
  const [org, setOrg] = useState(null);
  const [teams, setTeams] = useState([]);
  const [members, setMembers] = useState([]);
  const [clients, setClients] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      base44.entities.Organization.list("-created_at", 1).catch(() => []),
      base44.entities.Team.list().catch(() => []),
      base44.entities.TeamMember.list().catch(() => []),
      base44.entities.MSSPClientOrganization.list("-activated_at", 50).catch(() => []),
    ]).then(([o, t, m, c]) => {
      setOrg(o[0] || null); setTeams(t); setMembers(m); setClients(c); setLoading(false);
    });
  }, []);

  if (loading) return <DashboardPage title="Organization Management" badge="EDP-015"><LoadingSpinner /></DashboardPage>;

  return (
    <DashboardPage title="Organization Management" badge="EDP-015" subtitle="Teams, members and MSSP client records this platform actually stores">
      {org && (
        <div className="rounded-xl p-5 flex items-center gap-6 flex-wrap" style={{ background: "#111827", border: "1px solid #1F2937", borderLeft: "3px solid #3b82f6" }}>
          <Building2 size={32} className="text-blue-400" />
          <div>
            <h2 className="text-lg font-bold text-white">{org.name}</h2>
            <p className="text-xs text-slate-400">
              Plan: {org.plan || "—"} · {org.member_count ?? "—"} member{(org.member_count === 1) ? "" : "s"} · SLA {org.sla_tier || "—"}
              {org.onboarded_at ? ` · onboarded ${new Date(org.onboarded_at).toLocaleDateString("en-GB")}` : " · not onboarded"}
            </p>
          </div>
          <div className="flex items-center gap-6 ml-auto">
            {/* No organisation risk score is recorded for a tenant, so this states that instead of colouring a
                score of zero as though one had been measured. */}
            <div className="text-center">
              <p className="text-2xl font-bold text-slate-500">{typeof org.risk_score === "number" ? org.risk_score : "—"}</p>
              <p className="text-[10px] text-slate-500">{typeof org.risk_score === "number" ? "Risk Score" : "Risk not recorded"}</p>
            </div>
            <StatusBadge status={org.status} />
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">

        <SectionCard title="Teams">
          {teams.length === 0 ? <EmptyState message="No teams" /> : (
            <div className="space-y-2">
              {teams.map(t => (
                <div key={t.id} className="rounded-lg p-3" style={{ background: "#0a0f1e", border: "1px solid #1F2937" }}>
                  <div className="flex items-center gap-2">
                    <Users size={14} className="text-blue-400" />
                    <p className="text-sm font-semibold text-white flex-1">{t.name}</p>
                    <StatusBadge status={t.status} />
                  </div>
                  <p className="text-[10px] text-slate-500 mt-1">{t.team_type} · {t.member_count} members · {t.agent_count} agents</p>
                </div>
              ))}
            </div>
          )}
        </SectionCard>

        <SectionCard title="Team Members">
          {members.length === 0 ? <EmptyState message="No team members" /> : (
            <div className="space-y-2">
              {members.map(m => (
                <div key={m.id} className="rounded-lg p-3 flex items-center gap-2" style={{ background: "#0a0f1e", border: m.is_agent ? "1px solid #8b5cf6" : "1px solid #1F2937" }}>
                  <UserCog size={14} className={m.is_agent ? "text-purple-400" : "text-slate-400"} />
                  <div className="flex-1">
                    <p className="text-sm font-semibold text-white">{m.name}</p>
                    <p className="text-[10px] text-slate-500">{m.role} · {m.specialization}</p>
                  </div>
                  {m.is_agent && <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-purple-500/20 text-purple-400">AI AGENT</span>}
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <SectionCard title="MSSP onboarding record">
          {/* Tenant isolation is why this is one row: 011_rls_tenants limits tenants reads to your own id and 030
              forces the same rule on mssp_onboarding_records, so a provider cannot enumerate clients from here.
              A client list needs a provider scope that does not exist; saying "no clients" would hide that. */}
          <p className="text-[10px] text-slate-500 mb-2">
            This session can read only its own organisation, so this is your onboarding record rather than a client
            list. MRR and risk score are not recorded for a client here.
          </p>
          {clients.length === 0 ? <EmptyState message="This organisation has not been onboarded as a client" /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead><tr className="text-slate-500 border-b border-slate-700">
                  <th className="text-left py-2 px-3">Client</th><th className="text-left py-2 px-3">Plan</th><th className="text-left py-2 px-3">MRR</th><th className="text-left py-2 px-3">SLA</th><th className="text-left py-2 px-3">Isolation</th><th className="text-left py-2 px-3">Onboarded</th>
                </tr></thead>
                <tbody>
                  {clients.map(c => (
                    <tr key={c.id} className="border-b border-slate-800 hover:bg-blue-500/5">
                      <td className="py-2 px-3 text-white font-medium">{c.client_name || "—"}</td>
                      <td className="py-2 px-3 text-slate-400">{c.plan || "—"}</td>
                      <td className="py-2 px-3 text-emerald-400 font-medium">{typeof c.mrr_usd === "number" ? `$${(c.mrr_usd / 1000).toFixed(0)}K` : "—"}</td>
                      <td className="py-2 px-3 text-slate-400">{c.sla_tier || "—"}</td>
                      <td className="py-2 px-3">
                        {c.isolation_verified === true ? <span className="text-emerald-400">verified</span>
                          : c.isolation_verified === false ? <span className="text-red-400">probe failed</span>
                          : <span className="text-slate-500">—</span>}
                      </td>
                      <td className="py-2 px-3 text-slate-400">{c.performed_at ? new Date(c.performed_at).toLocaleDateString("en-GB") : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>

      </div>
    </DashboardPage>
  );
}