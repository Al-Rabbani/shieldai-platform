import React, { useEffect, useMemo, useRef, useState } from "react";
import { base44 } from "@/api/base44Client";
import { FileText, Paperclip, ShieldCheck, Upload, X } from "lucide-react";
import { logEvidenceActivity } from "@/lib/evidenceActivity";

/**
 * Attaches a support document to one or more controls of a framework, through the evidence vault.
 *
 * MEASURED 23 Dec 2026. This used to write an EvidenceLibrary row carrying title, file_url, frameworks and
 * control_ids. None of those columns exists: the vault is the `evidence` table, one row per stored object with
 * subject_type, subject_id, sha256, content_type, size_bytes and created_at. The row it wrote went nowhere, so an
 * "attached" document left no object the vault could verify and no entry the audit log could show.
 *
 * So the association is recorded in the two columns the vault actually has: subject_type "control:<framework>"
 * and subject_id the control refs joined by commas. It is derived back out on read rather than assumed, and a
 * document uploaded from another page (subject_type "manual-upload") simply does not appear under a framework.
 *
 * A free-text title is gone rather than silently discarded: the vault identifies a document by what it is
 * evidence for and by its own hash, and a label nobody stores is a field that lies about being kept.
 */

const labelOf = (row) => {
  const [kind, framework] = String(row?.subject_type || "").split(":");
  if (kind === "control") return `${framework || "control"} evidence${row?.subject_id ? ` · ${row.subject_id}` : ""}`;
  return String(row?.subject_type || "evidence");
};

const sizeOf = (bytes) => {
  if (bytes == null) return null;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

export default function EvidenceControlUploader({ frameworkKey, controls = [], onCredited }) {
  const [docs, setDocs] = useState([]);
  const [refs, setRefs] = useState([]);
  const [markComplete, setMarkComplete] = useState(true);
  const [file, setFile] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(null);
  const [checking, setChecking] = useState(null);
  const [integrity, setIntegrity] = useState({});
  const inputRef = useRef(null);

  async function load() {
    const rows = await base44.entities.EvidenceLibrary.list("-created_at", 300).catch(() => null);
    if (rows === null) { setError("The evidence vault could not be read."); setDocs([]); return; }
    setDocs(
      rows
        .map((row) => {
          const [kind] = String(row.subject_type || "").split(":");
          return {
            ...row,
            framework: String(row.subject_type || "").split(":")[1] || null,
            control_ids: kind === "control" && row.subject_id ? String(row.subject_id).split(",").filter(Boolean) : [],
          };
        })
        .filter((row) => row.framework === frameworkKey)
    );
  }

  useEffect(() => { load(); }, [frameworkKey]);

  const sortedControls = useMemo(
    () => [...controls].sort((a, b) => String(a.control_ref).localeCompare(String(b.control_ref))),
    [controls]
  );

  function toggle(ref) {
    setRefs((prev) => (prev.includes(ref) ? prev.filter((item) => item !== ref) : [...prev, ref]));
  }

  async function submit(event) {
    event.preventDefault();
    if (!file) return;
    setSaving(true);
    setError("");
    try {
      const me = await base44.auth.me().catch(() => null);
      /* POST /evidence takes the bytes as multipart, hashes them with sha256, stores them in the object store and
       * records the subject. That hash is what GET /evidence/{id}/verify later recomputes, so this is the only
       * upload path that leaves a document the vault can prove. */
      const record = await base44.evidence.upload(file, {
        subject_type: `control:${frameworkKey}`,
        subject_id: refs.length ? refs.join(",") : null,
      });
      await logEvidenceActivity({
        action: "upload",
        actor: me?.full_name || me?.email || null,
        record: { evidence_id: record?.id, title: labelOf(record) },
        detail: `Uploaded ${file.name} to ${frameworkKey}${refs.length ? ` for control ${refs.join(", ")}` : " with no control mapped"}`,
      });

      /* A document mapped to a control is its evidence: clear the gap and, by default, close the control so it
       * counts towards the framework's passing percentage. */
      const mapped = controls.filter((control) => refs.includes(control.control_ref));
      if (mapped.length > 0) {
        const stamp = markComplete
          ? { status: "complete", completed_at: new Date().toISOString(), completed_by: me?.full_name || me?.email || "" }
          : {};
        await base44.entities.ComplianceChecklistItem.bulkUpdate(
          mapped.map((control) => ({ id: control.id, evidence_missing: false, ...stamp }))
        );
        onCredited?.();
      }
      setRefs([]);
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
      await load();
    } catch (err) {
      setError(err?.response?.data?.error || err.message);
    }
    setSaving(false);
  }

  async function open(doc) {
    setOpening(doc.id);
    setError("");
    try {
      /* The list carries no URL on purpose: a download link is minted per request, valid 15 minutes, and forced to
       * an attachment disposition so a client-supplied content_type cannot render inline. */
      const record = await base44.evidence.download(doc.id);
      if (!record?.download_url) throw new Error("The vault returned no download link for this document.");
      window.open(record.download_url, "_blank", "noreferrer");
    } catch (err) {
      setError(err?.response?.data?.error || err.message);
    }
    setOpening(null);
  }

  async function verify(doc) {
    setChecking(doc.id);
    setError("");
    try {
      const result = await base44.evidence.verify(doc.id);
      setIntegrity((prev) => ({ ...prev, [doc.id]: result }));
      await logEvidenceActivity({
        action: "verify",
        record: { evidence_id: doc.id, title: labelOf(doc) },
        detail: `Integrity check ${result?.intact ? "matched" : "did not match"} the recorded sha256`,
      });
    } catch (err) {
      setError(err?.response?.data?.error || err.message);
    }
    setChecking(null);
  }

  return (
    <div className="pt-2 space-y-2" style={{ borderTop: "1px solid #1F2937" }}>
      <p className="text-[9px] uppercase font-bold text-slate-500">Control evidence documents</p>

      {docs.length === 0 ? (
        <p className="text-[9px] text-slate-600">No document is stored against this framework yet.</p>
      ) : (
        <div className="space-y-1">
          {docs.map((doc) => {
            const check = integrity[doc.id];
            return (
              <div key={doc.id} className="flex items-start gap-1.5">
                <FileText size={10} className="text-slate-500 mt-0.5 flex-shrink-0" />
                <div className="min-w-0 flex-1">
                  <button onClick={() => open(doc)} className="text-[10px] text-slate-300 hover:text-blue-300 text-left truncate block w-full">
                    {labelOf(doc)}{opening === doc.id ? " …" : ""}
                  </button>
                  <p className="text-[9px] text-slate-600">
                    {doc.control_ids.length > 0 ? `maps to ${doc.control_ids.join(", ")}` : "not mapped to a control"}
                    {doc.size_bytes != null ? ` · ${sizeOf(doc.size_bytes)}` : ""}
                    {doc.sha256 ? ` · sha256 ${String(doc.sha256).slice(0, 12)}…` : ""}
                  </p>
                  {check && (
                    <p className={`text-[9px] ${check.intact ? "text-emerald-400" : "text-red-400"}`}>
                      {check.intact ? "Stored bytes match the recorded hash" : "Stored bytes DO NOT match the recorded hash"}
                      {check.verdict ? ` (${check.verdict})` : ""}
                    </p>
                  )}
                </div>
                <button
                  onClick={() => verify(doc)}
                  aria-label={`Verify ${labelOf(doc)}`}
                  title="Recompute sha256 over the stored object"
                  className="text-slate-600 hover:text-emerald-400 flex-shrink-0"
                >
                  <ShieldCheck size={10} className={checking === doc.id ? "animate-pulse" : ""} />
                </button>
              </div>
            );
          })}
        </div>
      )}

      <p className="text-[9px] text-slate-600">
        A document cannot be removed from the vault from this page: there is no delete route, because evidence a
        caller can retract is not evidence.
      </p>

      <form onSubmit={submit} className="space-y-1.5">
        <label className="flex items-center gap-1.5 px-2 py-1.5 rounded-md text-[10px] bg-[#0a0f1e] border border-slate-700 text-slate-400 cursor-pointer">
          <Paperclip size={11} />
          <span className="truncate">{file ? file.name : "Choose file *"}</span>
          <input
            ref={inputRef}
            type="file"
            onChange={(event) => setFile(event.target.files?.[0] || null)}
            className="hidden"
            required
          />
        </label>

        {sortedControls.length > 0 && (
          <div>
            <p className="text-[9px] text-slate-500 mb-1">Map to controls (required to credit progress)</p>
            <div className="max-h-24 overflow-y-auto flex flex-wrap gap-1">
              {sortedControls.map((control) => {
                const active = refs.includes(control.control_ref);
                return (
                  <button
                    key={control.id}
                    type="button"
                    onClick={() => toggle(control.control_ref)}
                    title={control.title}
                    className={`text-[9px] px-1.5 py-0.5 rounded border transition ${active ? "bg-purple-500/25 text-purple-200 border-purple-500/50" : "text-slate-400 border-slate-700 hover:border-slate-500"}`}
                  >
                    {control.control_ref}
                  </button>
                );
              })}
            </div>
            {refs.length > 0 && (
              <button type="button" onClick={() => setRefs([])} className="text-[9px] text-slate-500 hover:text-slate-300 mt-1 flex items-center gap-0.5">
                <X size={8} /> clear selection
              </button>
            )}
            <label className="flex items-center gap-1.5 text-[9px] text-slate-400 mt-1">
              <input type="checkbox" checked={markComplete} onChange={(event) => setMarkComplete(event.target.checked)} className="accent-violet-500" />
              Mark mapped controls complete
            </label>
          </div>
        )}

        <button
          type="submit"
          disabled={saving || !file}
          className="w-full flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-purple-500/20 text-purple-200 border border-purple-500/40 hover:bg-purple-500/30 transition disabled:opacity-40"
        >
          <Upload size={11} /> {saving ? "Attaching…" : "Attach document"}
        </button>
        {error && <p className="text-[10px] text-red-400">{error}</p>}
      </form>
    </div>
  );
}
