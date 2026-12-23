import React from "react";
import { Link } from "react-router-dom";
import { FolderDown } from "lucide-react";

/* Google Drive is not connected here, and the page no longer pretends otherwise with buttons.
 *
 * MEASURED 23 Dec 2026. This page listed three Drive folders and offered an export button per folder, all driven
 * by gdsScheduledReports — a function this API does not implement. With no Google service account on the host,
 * nothing can list a folder, create one, or file a report into it. The folder picker, the export button and the
 * scan-sheet share card were three controls whose every path ended in a thrown error.
 *
 * What the platform CAN do is build the report content and write it locally: Custom Reports exports CSV and PDF,
 * and the compliance evidence pages bundle to PDF in the browser. Those are linked here instead. */
export default function DriveReportsPage() {
  return (
    <div className="space-y-4" style={{ background: "#0a0f1e", minHeight: "100vh" }}>
      <div className="flex items-start gap-3">
        <FolderDown size={22} className="text-slate-500 mt-0.5" />
        <div>
          <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-slate-500/15 text-slate-400 border border-slate-600">DRIVE-004 | EXPORTS</span>
          <h1 className="text-xl font-bold text-white mt-1">Google Drive reports</h1>
          <p className="text-xs text-slate-500">
            Not available on this host. No Google service account is installed, so no Drive folder can be listed,
            created or written to, and the scheduled-report function this page used does not exist on this API.
          </p>
        </div>
      </div>

      <div className="rounded-xl p-4 space-y-3" style={{ background: "#111827", border: "1px solid #1F2937" }}>
        <p className="text-xs font-bold text-white">Where the reports can be produced instead</p>
        <ul className="text-[11px] text-slate-400 space-y-1.5 list-disc pl-4">
          <li>
            <Link to="/reports/custom" className="text-blue-400 hover:text-blue-300 underline">Custom reports</Link> builds a
            briefing from stored records and exports it as CSV or PDF in the browser. Nothing leaves the host.
          </li>
          <li>
            <Link to="/compliance/evidence-vault" className="text-blue-400 hover:text-blue-300 underline">Compliance evidence vault</Link> bundles
            each framework's controls and evidence into a PDF.
          </li>
          <li>
            <Link to="/compliance/audit-log" className="text-blue-400 hover:text-blue-300 underline">Evidence audit log</Link> shows the
            chain-of-custody trail with a hash per entry, which is what an auditor is usually asking for.
          </li>
        </ul>
        <p className="text-[11px] text-slate-500 pt-2 border-t border-slate-800">
          Connecting Drive would mean installing a service account with Drive scope and restoring the report
          function. Until both exist, this page stays a signpost rather than a set of dead buttons.
        </p>
      </div>
    </div>
  );
}
