import { useState } from "react";
import { api, explain } from "../api";

type Item = { map_id: string; version: number; status: string; email: string; name: string; created_at: string };
type Detail = {
  map_id: string; status: string; email: string; name: string; declaration: { domain_summary?: string; source?: string; injection_suspected?: boolean };
  topics: { topic_id: string; name: string; zone: string }[]; cells: { table: string; column: string; tier: number; activities: string[] }[];
};

export const ZONE_ORDER = ["core", "adjacent", "outside"];
export const byZone = (t: Detail["topics"]) => [...t].sort((a, b) => ZONE_ORDER.indexOf(a.zone) - ZONE_ORDER.indexOf(b.zone) || a.name.localeCompare(b.name));

export default function MapsPanel({ token }: { token: string }) {
  const [status, setStatus] = useState("draft");
  const [items, setItems] = useState<Item[]>([]);
  const [open, setOpen] = useState<Detail | null>(null);
  const [msg, setMsg] = useState("");
  const run = async (fn: () => Promise<void>) => { setMsg(""); try { await fn(); } catch (e) { setMsg(explain(e)); } };
  const load = () => run(async () => setItems((await api<{ maps: Item[] }>(`/v1/admin/maps?status=${status}`, { token })).maps));
  const ZONE: Record<string, string> = { core: "good", adjacent: "warn", outside: "crit" };
  return (
    <section aria-label="Knowledge maps" className="stack lg">
      <div className="page-head"><div><h1>Knowledge maps</h1><p>The declared area of work for each researcher. Publish a draft to make it live.</p></div></div>
      <div className="row">
        <div className="seg" role="group" aria-label="Map status">
          {["draft", "live", "superseded"].map((s) => <button key={s} aria-pressed={status === s} onClick={() => setStatus(s)}>{s}</button>)}</div>
        <button className="btn" onClick={() => void load()}>Load</button>
      </div>
      {items.length > 0 && <div className="tbl-wrap"><table>
        <thead><tr><th>Researcher</th><th>Version</th><th>Status</th></tr></thead>
        <tbody>{items.map((m) => (
          <tr key={m.map_id} className={`click ${open?.map_id === m.map_id ? "sel" : ""}`} onClick={() => void run(async () => setOpen(await api<Detail>(`/v1/admin/maps/${m.map_id}`, { token })))}>
            <td><b>{m.name}</b><br /><span className="muted small">{m.email}</span></td><td className="num">v{m.version}</td><td><span className="chip">{m.status}</span></td></tr>))}</tbody>
      </table></div>}
      {open && (
        <article className="card stack" aria-label="Map detail">
          <div className="row between"><h2>{open.name}</h2><span className="chip">{open.status}</span></div>
          <p>{open.declaration.domain_summary ?? "No summary."} <span className="muted small">(from {open.declaration.source ?? "unknown"})</span></p>
          {open.declaration.injection_suspected && <div className="banner crit" role="note"><span>The answers contained text that tries to instruct the model. Read them before publishing.</span></div>}
          <div><div className="lab">Topics</div><div className="chips" style={{ marginTop: 0 }}>{byZone(open.topics).map((t) => <span key={t.topic_id} className={`chip ${ZONE[t.zone] ?? ""}`}>{t.zone}: {t.name}</span>)}</div></div>
          <div><div className="lab">Approved columns</div><div className="tbl-wrap"><table>
            <thead><tr><th>Column</th><th>Tier</th><th>Activities</th></tr></thead>
            <tbody>{open.cells.map((c) => <tr key={`${c.table}.${c.column}`}><td className="mono">{c.table}.{c.column}</td><td className="num">{c.tier}</td><td className="small">{c.activities.join(", ")}</td></tr>)}</tbody></table></div></div>
          {open.status === "draft" && <div className="row"><button className="btn primary" onClick={() => void run(async () => { await api(`/v1/admin/maps/${open.map_id}/publish`, { token, method: "POST", body: {} }); setOpen(null); await load(); })}>Publish this map</button></div>}
        </article>)}
      {msg && <p className="alert" role="alert">{msg}</p>}
    </section>
  );
}
