import { useState } from "react";
import { api, explain } from "../api";

export type MyRequest = {
  request_id: string; kind: string; status: string; version: number; submitted_at: string; sla_due_at: string; months: number; decided_at: string | null;
  tables: { table_id: string; name: string; database: string }[]; question: string | null; grants: { table: string; expires_at: string | null }[];
  history: { at: string | null; who: string; text: string }[];
  decision: { outcome: string; reason_code: string; note: string | null; decided_at: string } | null;
  appeal: { status: string; text: string; submitted_at: string; note: string | null } | null;
};

const TRACK = ["Submitted", "Under review", "Decision"] as const;
/** Where the request is on the three-step track: which step is current and whether the last one went badly. */
export function track(status: string): { at: number; bad: boolean } {
  if (status === "submitted") return { at: 0, bad: false };
  if (status === "under_review" || status === "more_info_needed") return { at: 1, bad: false };
  return { at: 2, bad: status === "declined" || status === "expired" };
}
const WORDS: Record<string, string> = { submitted: "Waiting for review", under_review: "Being reviewed", more_info_needed: "We need more from you", approved: "Approved", declined: "Declined", expired: "Expired" };
const day = (s: string | null) => (s ? s.slice(0, 10) : "");

export default function RequestStatus({ token, req, canSubmit, onChange, onRedeclare }: { token: string; req: MyRequest; canSubmit: boolean; onChange: () => void; onRedeclare: () => void }) {
  const [text, setText] = useState("");
  const [msg, setMsg] = useState("");
  const t = track(req.status);
  const send = (path: string) => { setMsg(""); void api(path, { token, body: { body: text } }).then(() => { setText(""); onChange(); }).catch((e) => setMsg(explain(e))); };
  return (
    <div className="stack lg">
      <div className="card stack">
        <div className="card-h"><h3>Your request</h3><span className={`chip ${req.status === "approved" ? "good" : req.status === "declined" ? "crit" : req.status === "more_info_needed" ? "warn" : ""}`}>{WORDS[req.status] ?? req.status}</span></div>
        <div className="track-s" aria-label="Progress">{TRACK.map((s, i) => <div key={s} className={`st ${i < t.at ? "done" : i === t.at ? `now ${t.bad ? "bad" : ""}` : ""}`}>{i === 2 && req.status !== "submitted" && t.at === 2 ? (WORDS[req.status] ?? s) : s}</div>)}</div>
        <div className="sumrow"><span>Version</span><b>{req.version}{req.kind !== "initial" ? ` (${req.kind})` : ""}</b></div>
        <div className="sumrow"><span>Submitted</span><b>{day(req.submitted_at)}</b></div>
        {t.at < 2 && <div className="sumrow"><span>Answer expected by</span><b>{day(req.sla_due_at)}</b></div>}
        <div className="sumrow"><span>Datasets</span><b className="mono">{req.tables.map((x) => x.name).join(", ")}</b></div>
      </div>

      {req.status === "more_info_needed" && (
        <div className="card stack"><h3>A reviewer asked</h3>
          <div className="note"><p style={{ color: "var(--ink)", margin: 0 }}>{req.question ?? "Please add more detail to your request."}</p></div>
          <textarea className="textarea" rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label="Your reply" placeholder="Your answer" />
          <div className="row"><button className="btn primary" disabled={text.trim().length < 10} onClick={() => send("/v1/me/access-request/reply")}>Send reply</button></div>
        </div>)}

      {req.status === "approved" && (
        <div className="card stack"><h3>Your access</h3>
          {req.grants.length === 0 ? <p className="muted">No active grants.</p> : req.grants.map((g) => <div key={g.table} className="sumrow"><span className="mono">{g.table}</span><b>until {day(g.expires_at)}</b></div>)}
          {req.decision?.outcome === "approved_reduced" && <div className="banner warn"><span>The reviewer approved less than you asked for. {req.decision.note}</span></div>}
          {canSubmit && <div className="row"><button className="btn" onClick={onRedeclare}>Change what I am doing with the data</button></div>}
        </div>)}

      {req.status === "declined" && (
        <div className="card stack"><h3>This request was declined</h3>
          {req.decision?.note && <p>{req.decision.note}</p>}
          {req.appeal
            ? <div className="note"><b>Your appeal is {req.appeal.status.replace("_", " ")}.</b><p style={{ margin: "6px 0 0" }}>{req.appeal.text}</p>{req.appeal.note && <p><b>Reviewer:</b> {req.appeal.note}</p>}</div>
            : <>
              <p className="muted">You can appeal once. A different reviewer will look at it.</p>
              <textarea className="textarea" rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label="Your appeal" placeholder="Why should this be reconsidered?" />
              <div className="row"><button className="btn primary" disabled={text.trim().length < 10} onClick={() => send("/v1/me/access-request/appeal")}>Send appeal</button>
                {canSubmit && <button className="btn" onClick={onRedeclare}>Start a new request instead</button>}</div></>}
        </div>)}

      <div className="card stack"><h3>History</h3>
        {req.history.map((h, i) => <div key={i} className="ev"><span className="id">{day(h.at)}</span><span><b>{h.who}</b> {h.text}</span></div>)}
      </div>
      {msg && <p className="alert" role="alert">{msg}</p>}
    </div>
  );
}
