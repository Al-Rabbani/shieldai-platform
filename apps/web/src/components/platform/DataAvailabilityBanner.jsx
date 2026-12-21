import React, { useEffect, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { unavailableEntities, unavailableReasons, storeServedEntities } from "@/api/base44Client";

/**
 * Names what this platform cannot serve, and why, instead of letting it read as zero.
 *
 * The surface asks for entity names the platform may not have a store for. Those reads resolve to an
 * empty list, and because most pages wrap the call in .catch(() => []) a missing data source and a
 * measured zero look identical on screen. In a security product that is the worst possible ambiguity:
 * "0 open critical findings" and "we cannot see open critical findings" must never be the same picture.
 *
 * The counts are deliberately not written here. An earlier version of this comment stated a total, an
 * answered count and a missing count, and all three were wrong within a day of being written. The
 * measured figures live in
 * docs/product-surface/coverage-baseline.json and are recomputed by tests/test_product_surface.py;
 * this file reads the live record instead of quoting a number that goes stale.
 *
 * The adapter publishes three things and this banner uses all three:
 *   unavailableEntities()  names the platform refused
 *   unavailableReasons()   WHY, when the platform said why (a missing capability and a missing grant
 *                          are different problems and the reader cannot tell them apart from a name)
 *   storeServedEntities()  names read from their own table by the store route, so a store read is not
 *                          presented as an explicit route
 *
 * The record is session-wide, not per page: it fills with whatever mounted before, so the wording says
 * "this app" rather than "this page". Measured on /v2/cloud, the page asks five names of which four are
 * served, and the banner reported two - the other had been recorded on an earlier page.
 * It is deliberately not dismissible to a silent state: closing it keeps a marker in place.
 */

/* Every reason the platform publishes, in words. tests/data-availability-banner.test.mjs reads the
 * reason strings out of apps/api/gds_api/entity_read_api.py and fails if one has no text here, so a new
 * refusal cannot reach a page as a raw token. */
export const REASON_TEXT = {
  no_tenant_scoped_store: "the platform has no tenant-scoped table under that name",
  /* The entity has a store, but that table carries no tenant_id, so a read could not be scoped to the
   * caller's own data. Refused rather than served unscoped. */
  mapped_store_has_no_tenant_id: "the store behind that name is not tenant-scoped, so it is not read",
  not_an_entity_name: "the name is not a valid entity name",
  unreadable_store_name: "the name resolves to a table this route will not read",
  no_reason_published: "the platform did not state a reason",
};

function reasonText(reason) {
  return REASON_TEXT[reason] || `unrecognised reason (${reason})`;
}

export default function DataAvailabilityBanner() {
  const [missing, setMissing] = useState([]);
  const [reasons, setReasons] = useState({});
  const [served, setServed] = useState([]);
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    /* Refusals accumulate as pages mount and as store reads resolve, so sample a few times rather than
     * once: a single early read reported two missing names on a page that asks five. */
    const read = () => {
      setMissing(unavailableEntities());
      setReasons(unavailableReasons());
      setServed(storeServedEntities());
    };
    const timers = [800, 4000, 9000].map((delay) => setTimeout(read, delay));
    return () => timers.forEach(clearTimeout);
  }, []);

  if (missing.length === 0) return null;

  if (hidden) {
    return (
      <button
        onClick={() => setHidden(false)}
        className="w-full text-[10px] py-1 px-3 text-left"
        style={{ background: "#2a1f00", color: "#eab308" }}
        title="Some panels in this app ask for data this platform does not serve"
      >
        {missing.length} data source{missing.length === 1 ? "" : "s"} unavailable on this platform · show
      </button>
    );
  }

  return (
    <div className="w-full px-3 py-2 text-[11px]" style={{ background: "#2a1f00", borderBottom: "1px solid #4a3600" }}>
      <div className="flex items-start gap-2">
        <AlertTriangle className="w-3.5 h-3.5 flex-shrink-0 mt-0.5" style={{ color: "#eab308" }} />
        <div className="flex-1">
          <span className="font-bold" style={{ color: "#eab308" }}>
            {missing.length} data source{missing.length === 1 ? "" : "s"} requested by this app are not served by this platform.
          </span>{" "}
          <span className="text-slate-400">
            Their panels show nothing. That is an absence, not a measured zero.
          </span>{" "}
          <button onClick={() => setOpen((v) => !v)} className="underline" style={{ color: "#eab308" }}>
            {open ? "hide names and reasons" : "show names and reasons"}
          </button>
          {served.length > 0 && (
            <div className="mt-1 text-[10px] text-slate-500">
              {served.length} further source{served.length === 1 ? " is" : "s are"} read directly from
              their own table, so {served.length === 1 ? "it is" : "they are"} served, not missing:{" "}
              <span className="font-mono break-all">{served.join(", ")}</span>
            </div>
          )}
          {open && (
            <ul className="mt-1 text-[10px] text-slate-400 font-mono break-all space-y-0.5">
              {missing.map((name) => (
                <li key={name}>
                  {name} — {reasonText(reasons[name] || "no_reason_published")}
                </li>
              ))}
            </ul>
          )}
        </div>
        <button onClick={() => setHidden(true)} title="Collapse" className="text-slate-500 hover:text-slate-300">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
}
