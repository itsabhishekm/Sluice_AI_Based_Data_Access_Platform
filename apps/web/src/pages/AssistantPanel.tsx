import { useState } from "react";
import { api, explain } from "../api";
import RichText from "../RichText";
import { ago } from "../admin/logic";
import { MyView, lastVersion, useMyViews } from "./ViewsPanel";

type Msg = { role: "me" | "ai"; text: string; notice?: boolean };

/** A failed question still gets an answer in the conversation, styled as a notice, rather than an alert under the input. */
export const failedReply = (e: unknown): Msg => ({ role: "ai", text: explain(e), notice: true });
const fmt = (n: number) => n.toLocaleString("en-US");

/** The data assistant: a left rail that says exactly what it can see, and a chat that works on that view only. */
export default function AssistantPanel({ token, data, viewId, onViews, onEdit, onPick }: { token: string; data: ReturnType<typeof useMyViews>; viewId: string; onViews: () => void; onEdit: () => void; onPick: (id: string) => void }) {
  const { views, keys, reload } = data;
  const [chats, setChats] = useState<Record<string, Msg[]>>({});
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState("");
  const [sql, setSql] = useState("");
  const [rows, setRows] = useState<Record<string, unknown>[] | null>(null);
  const [err, setErr] = useState("");
  if (!views) return <span className="spin" />;
  const live = views.filter((v) => v.status === "ready");
  if (!live.length) return (<><div className="page-head"><div><h1>Data assistant</h1></div></div><div className="card empty"><h2>No active view yet</h2><p>Create a view first. Sluice creates its API, and the data assistant then works on that view only.</p><button className="btn primary" onClick={onViews}>Go to my views</button></div></>);
  const v: MyView = live.find((x) => x.view_id === viewId) ?? live[0], l = lastVersion(v), list = chats[v.view_id] ?? [];
  const k = keys.find((x) => x.view_name === v.name && x.status === "active");
  const push = (m: Msg) => setChats((c) => ({ ...c, [v.view_id]: [...(c[v.view_id] ?? []), m] }));
  const names = l.columns.map((c) => c.name);
  const ask = async (q: string) => {
    if (!q.trim() || busy) return;
    setErr(""); push({ role: "me", text: q }); setInput(""); setBusy(true);
    try { push({ role: "ai", text: (await api<{ message: string }>("/v1/analyze", { token, body: { question: q, view_id: v.view_id } })).message }); } catch (e) { push(failedReply(e)); } finally { setBusy(false); }
  };
  const rotate = async () => {
    try { const r = await api<{ api_key: string }>(`/v1/views/${v.view_id}/keys${k ? "/rotate" : ""}`, { token, method: "POST", body: {} }); setKey(r.api_key); await reload(); } catch (e) { setErr(explain(e)); }
  };
  return (
    <div className="chat">
      <aside className="chat-l">
        <div style={{ marginBottom: 14 }}><button className="btn back sm" onClick={onViews}>← Views</button></div>
        <div className="lab" style={{ marginBottom: 6 }}>ACTIVE VIEW</div>
        {live.length > 1 ? <select className="select" value={v.view_id} onChange={(e) => onPick(e.target.value)} aria-label="View">{live.map((x) => <option key={x.view_id} value={x.view_id}>{x.name}</option>)}</select> : <div className="ph">{v.name}</div>}
        <p className="muted small">Version {l.version} · Active · {ago(l.saved_at)}</p>
        <div className="note" style={{ marginTop: 14 }}><p>The assistant is restricted to the selected view and row limit defined during view creation.</p></div>
        <div className="lab" style={{ margin: "22px 0 6px" }}>COLUMNS IN SCOPE · {l.columns.length}</div>
        <div className="mono small cols-in">{names.map((n) => <div key={n}>{n}</div>)}</div>
        <div className="lab" style={{ margin: "22px 0 6px" }}>YOUR API</div>
        <div className="mono small apibox">GET {location.host}/v1/views/{v.name}</div>
        <p className="small muted" style={{ marginTop: 6 }}>Key shown once at creation. <button className="link" onClick={() => void rotate()}>{k ? "Rotate key" : "Create key"}</button></p>
        {key && <div className="keybox small" style={{ marginTop: 6 }}>{key}</div>}
        <details style={{ marginTop: 22 }}><summary className="small">Run a SELECT</summary>
          <textarea className="textarea mono" value={sql} onChange={(e) => setSql(e.target.value)} aria-label="SQL" rows={4} placeholder="SELECT ..." style={{ marginTop: 8 }} />
          <button className="btn sm" style={{ marginTop: 6 }} disabled={!sql.trim()} onClick={() => { setErr(""); api<{ rows: Record<string, unknown>[] }>("/v1/sql", { token, body: { sql } }).then((r) => setRows(r.rows)).catch((e) => setErr(explain(e))); }}>Run</button>
          {rows && (rows.length === 0 ? <p className="muted small">No rows.</p> : <div className="smp-w tbl-wrap" style={{ marginTop: 8 }}><table><thead><tr>{Object.keys(rows[0]).map((c) => <th key={c} className="mono">{c}</th>)}</tr></thead><tbody>{rows.map((r, i) => <tr key={i}>{Object.values(r).map((x, j) => <td key={j} className="mono">{String(x)}</td>)}</tr>)}</tbody></table></div>)}
        </details>
        <div className="grow" />
        <div className="side-foot"><button className="link" onClick={onEdit}>Edit view</button><p className="small muted">A new version, which may need review.</p></div>
      </aside>
      <div className="chat-mid">
        <div className="chat-head"><b>Data assistant</b><span className="chip mono">Scope: {v.name} v{l.version}</span><span className="chip mono">{fmt(l.row_limit)} rows max</span><span className="grow" /><button className="link" onClick={() => setChats((c) => ({ ...c, [v.view_id]: [] }))}>New chat</button></div>
        <div className="chat-scroll" aria-live="polite">{list.length ? <>{list.map((m, i) => <div key={i} className={`msg ${m.role}${m.notice ? " notice" : ""}`}>{m.role === "ai" && !m.notice ? <RichText text={m.text} /> : m.text}</div>)}{busy && <div className="msg ai typing"><span className="spin" /></div>}</> :
          <div className="chat-empty"><h2>Data assistant</h2><p className="muted" style={{ maxWidth: "56ch", marginTop: 6 }}>Ask for counts, averages, comparisons or a summary. I only see the columns and rows in this view.</p></div>}</div>
        <div className="chat-in">
          <form className="inrow" onSubmit={(e) => { e.preventDefault(); void ask(input); }}><input className="input" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask anything about the data in your view" autoComplete="off" aria-label="Message" /><button className="btn primary" type="submit" disabled={busy || !input.trim()}>Send</button></form>
          {err && <p className="alert" role="alert">{err}</p>}
        </div>
      </div>
    </div>);
}
