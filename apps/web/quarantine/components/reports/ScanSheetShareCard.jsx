import React from "react";
import { Sheet } from "lucide-react";

/* No weekly scan sheet exists, so there is nothing to share.
 *
 * MEASURED 23 Dec 2026. This card offered an email field and a Share button that invoked gdsWeeklyScanSheet,
 * which this API does not implement. Nothing writes a Google Sheet — there is no Google service account on this
 * host — so the click could only throw, and the card's own description ("every Monday's scan log is written to
 * one Google Sheet") described a job that does not run.
 *
 * The scan log itself is real: scan_schedules and the findings tables record every executed scan. It is readable
 * in the platform, not in a spreadsheet. */
export default function ScanSheetShareCard() {
  return (
    <div className="rounded-xl p-3 space-y-1" style={{ background: "#111827", border: "1px solid #1F2937" }}>
      <p className="text-xs font-bold text-white flex items-center gap-1.5">
        <Sheet size={13} className="text-slate-500" /> Weekly scan log spreadsheet
      </p>
      <p className="text-[10px] text-slate-500">
        Not available: nothing on this platform writes a Google Sheet. There is no Google service account here, and
        the sharing function this card used does not exist, so an address typed into it could never have been
        shared with. Scan history is recorded in the platform's own scan and findings tables.
      </p>
    </div>
  );
}
