import { useState } from "react";
import { api, explain } from "../api";

export type Proposal = { proposal_id: string; map_version: number; status: string; reason: string | null; topics: string[]; sessions: number; email: string; name: string; created_at: string };

// What the admin is asked to decide, in words. A needs_redeclare proposal only records the decision: the researcher redeclares through the form.
export const describe = (p: Proposal): string =>
  p.reason === "needs_redeclare"
    ? `${p.name} was flagged and the admin chose "needs redeclare". Accepting records that; the researcher then redeclares on the access form.`
    : `${p.name} returned to ${p.topics.length ? p.topics.join(", ") : "an adjacent topic"} in ${p.sessions} sessions. Accepting makes ${p.topics.length === 1 ? "it a core topic" : "them core topics"} of their live map.`;

export default function ProposalsPanel({ token }: { token: string }) {
  const [items, setItems] = useState<Proposal[]>([]);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState("");
  const run = async (fn: () => Promise<void>) => { setMsg(""); try { await fn(); } catch (e) { setMsg(explain(e)); } };
  const load = () => run(async () => setItems((await api<{ proposals: Proposal[] }>("/v1/admin/map-proposals?status=proposed", { token })).proposals));
  const decide = (p: Proposal, accept: boolean) => run(async () => {
    await api(`/v1/admin/map-proposals/${p.proposal_id}/decision`, { token, body: { accept, note: note || null } });
    await load();
  });
  return (
    <section aria-label="Map change proposals" className="stack lg">
      <div className="page-head"><div><h1>Map change proposals</h1><p>Changes the monitor suggests to a researcher's live map. Nothing changes until you accept.</p></div></div>
      <div className="row"><button className="btn" onClick={() => void load()}>Load</button>
        <input className="input" style={{ maxWidth: 320 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note (optional)" aria-label="Proposal note" /></div>
      {items.length === 0 ? <div className="card empty"><h2>No open proposals</h2></div> : (
        <div className="stack">{items.map((p) => (
          <div key={p.proposal_id} className="card stack">
            <p>{describe(p)}</p>
            <div className="row between"><span className="muted small">{p.email} · map v{p.map_version}</span>
              <span className="row"><button className="btn primary sm" onClick={() => void decide(p, true)}>Accept</button><button className="btn sm" onClick={() => void decide(p, false)}>Reject</button></span></div>
          </div>))}
        </div>)}
      {msg && <p className="alert" role="alert">{msg}</p>}
    </section>
  );
}
