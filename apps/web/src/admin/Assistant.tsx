import { useEffect, useRef, useState } from "react";
import { api, explain } from "../api";
import RichText from "../RichText";
import { Route } from "./route";

type Turn = { q: string; summary?: string; sql?: string; rows?: Record<string, unknown>[]; error?: string };

const GENERAL = ["Which open requests are High, and why?", "Which review clocks are closest to overdue?", "Which users have both a drift and a collusion flag?"];
const LABEL: Record<string, string> = { req: "Access request", drift: "Drift flag", collusion: "Collusion flag", user: "User", views: "View", users: "Users", requests: "Access requests" };
const short = (id: string) => id.slice(0, 4).toUpperCase();

/** A side panel on every admin page. It reads the same records the console shows and cannot change any of them. */
export default function Assistant({ token, route, open, wide, onClose, onWide }: { token: string; route: Route; open: boolean; wide: boolean; onClose: () => void; onWide: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) document.getElementById("assist-in")?.focus(); }, [open]);
  useEffect(() => { scroll.current?.scrollTo({ top: scroll.current.scrollHeight }); }, [turns, busy]);
  if (!open) return null;

  const label = route.id ? `${LABEL[route.name] ?? "Admin"} ${short(route.id)}` : LABEL[route.name] ?? "All admin data";
  const sugg = route.id ? [`Summarise ${label}`, ...GENERAL.slice(0, 2)] : GENERAL;
  const ask = async (text: string) => {
    const question = text.trim(); if (!question || busy) return;
    setQ(""); setBusy(true);
    try { const r = await api<{ sql: string; summary?: string; rows: Record<string, unknown>[] }>("/v1/admin/assistant", { token, body: { question } }); setTurns((t) => [...t, { q: question, ...r }]); }
    catch (e) { setTurns((t) => [...t, { q: question, error: explain(e) }]); }
    finally { setBusy(false); }
  };

  return (
    <aside id="assist" aria-label="Assistant">
      <header className="a-h"><div className="a-t"><b>Assistant</b><span className="a-ro">Read only</span></div>
        <div className="a-hb">
          <button className="a-ib" onClick={() => setTurns([])} title="New thread" aria-label="New thread"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg></button>
          <button className="a-ib" onClick={onWide} title={wide ? "Narrow" : "Widen"} aria-label="Resize"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{wide ? <path d="M15 6l6 6-6 6M3 12h18" /> : <path d="M9 6l-6 6 6 6M21 12H3" />}</svg></button>
          <button className="a-ib" onClick={onClose} title="Close" aria-label="Close assistant"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg></button>
        </div></header>
      <section className="a-ctx"><span className="a-eye" aria-hidden="true"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></svg></span>
        <div><div className="a-k">Reading</div><div className="a-v">{label}</div></div></section>
      <div className="a-scroll" aria-live="polite" ref={scroll}>
        {turns.length === 0 ? (
          <div><div className="a-k" style={{ margin: "18px 0 6px" }}>Try</div>
            {sugg.map((s) => <button key={s} className="a-q" onClick={() => void ask(s)}><span>{s}</span><i aria-hidden="true">→</i></button>)}</div>
        ) : turns.map((t, i) => (
          <article key={i} className="th"><p className="q"><span className="qm">Q</span>{t.q}</p>
            <div className="an">{t.error ? <div className="note warn"><b>It could not answer</b><p>{t.error}</p></div> : <>
              <div><RichText text={t.summary ?? (t.rows?.length ? `${t.rows.length} row${t.rows.length === 1 ? "" : "s"} found.` : "Nothing matched.")} /></div>
              {t.rows && t.rows.length > 0 && <details className="more"><summary>Show the {t.rows.length} row{t.rows.length === 1 ? "" : "s"}</summary><div className="smp-w small"><table><thead><tr>{Object.keys(t.rows[0]).map((k) => <th key={k} className="mono">{k}</th>)}</tr></thead>
                <tbody>{t.rows.slice(0, 20).map((r, j) => <tr key={j}>{Object.values(r).map((v, k) => <td key={k} className="mono">{String(v)}</td>)}</tr>)}</tbody></table></div></details>}
              {t.sql && <details className="more"><summary>Query it ran</summary><pre className="code">{t.sql}</pre></details>}</>}</div></article>))}
        {busy && <div className="th"><div className="an typing"><i /><i /><i /></div></div>}
      </div>
      <footer className="a-f2">
        {turns.length > 0 && <div className="a-more">{sugg.slice(0, 2).map((s) => <button key={s} className="a-pill" onClick={() => void ask(s)}>{s}</button>)}</div>}
        <form className="a-box" onSubmit={(e) => { e.preventDefault(); void ask(q); }}>
          <input className="a-in" id="assist-in" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about this page or anything else" autoComplete="off" aria-label="Message" />
          <button className="a-send" type="submit" aria-label="Send"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg></button></form>
        <p className="a-note">Cannot approve, decline or suspend. <span className="mono">/</span> to open</p>
      </footer>
    </aside>
  );
}
