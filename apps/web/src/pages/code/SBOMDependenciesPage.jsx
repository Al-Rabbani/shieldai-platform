import React from "react";
import { PackageX } from "lucide-react";

/* No SBOM is generated on this platform, and no licence is scored.
 *
 * MEASURED 23 Dec 2026. This page read two entities with no table behind either: SBOM (no sboms table, nothing
 * writes one) and LicenseRisk (no license_risks table, nothing scores a licence). Every tile was therefore a zero
 * over an absence, and the "AI SBOM Analysis" button asked the agent to reason about those zeros as if they were a
 * measured bill of materials — a prompt built on nothing, producing a confident answer about nothing.
 *
 * What DOES exist is component_lifecycle: a register of components with the version detected, the support and
 * end-of-life dates, and a lifecycle status. That is dependency lifecycle data, not an SBOM, and it is shown where
 * it is read rather than re-badged here. Generating an SBOM means running a generator against a build and storing
 * the result; until that exists, this page says so. */
export default function SBOMDependenciesPage() {
  return (
    <div className="min-h-screen p-4 space-y-4" style={{ background: "#050b14" }}>
      <div className="flex items-center gap-3 flex-wrap">
        <h1 className="text-xl font-bold text-white">SBOM & supply chain</h1>
      </div>

      <div className="rounded-xl p-6 text-center" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        <PackageX size={24} className="mx-auto text-slate-600 mb-3" />
        <p className="text-sm font-semibold text-white">No software bill of materials is generated on this platform</p>
        <p className="text-xs text-slate-500 mt-2 max-w-2xl mx-auto">
          Nothing here runs an SBOM generator against a build, so there is no component inventory, no dependency tree
          and no package-level licence record to display. The page previously showed four counters reading two tables
          that do not exist, which made an absence look like a clean result.
        </p>
        <p className="text-xs text-slate-500 mt-2 max-w-2xl mx-auto">
          Component end-of-life data IS recorded, in the component lifecycle register: each row carries the detected
          version, the support end date, the end-of-life date and the days remaining. That is a narrower claim than
          an SBOM and it is not shown here as one.
        </p>
      </div>
    </div>
  );
}
