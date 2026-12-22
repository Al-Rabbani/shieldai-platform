import React, { useCallback, useEffect, useRef, useState } from "react";
import { base44 } from "@/api/base44Client";

const POLL_MS = 10000;

/**
 * The incident war room.
 *
 * MEASURED 22 Dec 2026: this panel read and wrote `IncidentComment`, an entity with no table. Every message was
 * discarded behind a `.catch(() => {})`, the send button reported nothing, and the empty state said "Say something
 * to the team" - so a responder typed into a void during an incident. It also called `subscribe()` for live
 * updates, which the platform cannot do: the adapter's subscribe is a no-op that returns an unsubscribe function.
 *
 * A message is now a hashed entry in incident_timeline (entry_type='comment'), the incident's own append-only
 * history, and the author is the session's user rather than a name this component invents. There is no push, so
 * the panel POLLS and says so instead of implying it is live.
 */
export default function IncidentCommsPanel({ incidentId }) {
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const endRef = useRef(null);

  const load = useCallback(async () => {
    if (!incidentId) return;
    try {
      const response = await base44.incidentComms.list(incidentId, { limit: 200 });
      setMessages(response?.items || []);
      setError(null);
    } catch (err) {
      setError(err?.message || "Could not read the incident history.");
    } finally {
      setLoaded(true);
    }
  }, [incidentId]);

  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);

  async function send(e) {
    e.preventDefault();
    const message = text.trim();
    if (!message || sending) return;
    setSending(true);
    setError(null);
    try {
      const response = await base44.incidentComms.post(incidentId, message);
      if (response?.item) setMessages((prev) => [...prev, response.item]);
      setText("");
    } catch (err) {
      // The message is kept in the box: a responder must not lose what they wrote because a write failed.
      setError(err?.message || "The message was not saved.");
    }
    setSending(false);
  }

  return (
    <div>
      <p className="text-[10px] text-slate-500 uppercase mb-1">
        🗨️ Incident history <span className="normal-case text-slate-600">· refreshes every {POLL_MS / 1000}s, no live push</span>
      </p>
      <div className="rounded-lg p-2 space-y-2 max-h-48 overflow-y-auto" style={{ background: "#0a0f1e", border: "1px solid #1F2937" }}>
        {!loaded ? (
          <p className="text-xs text-slate-600 py-2 text-center">Reading the incident history…</p>
        ) : messages.length === 0 ? (
          <p className="text-xs text-slate-600 py-2 text-center">No entries yet. What you write here is recorded on the incident.</p>
        ) : (
          messages.map((m, i) => (
            <div key={m.id || i} className="text-xs">
              <span className="font-bold text-blue-400">{m.actor || "Responder"}: </span>
              <span className="text-slate-300">{m.description || m.message}</span>
            </div>
          ))
        )}
        <div ref={endRef} />
      </div>
      {error && <p className="text-[10px] text-red-300 mt-1">{error}</p>}
      <form onSubmit={send} className="flex gap-2 mt-2">
        <input
          value={text} onChange={e => setText(e.target.value)} placeholder="Post an update..."
          className="flex-1 rounded-lg px-3 py-2 text-xs bg-slate-900 border border-slate-700 text-white"
        />
        <button type="submit" disabled={sending || !text.trim()} className="px-3 py-2 rounded-lg text-xs font-bold bg-blue-500 text-white hover:bg-blue-600 transition disabled:opacity-50">
          {sending ? "Saving…" : "Send"}
        </button>
      </form>
    </div>
  );
}
