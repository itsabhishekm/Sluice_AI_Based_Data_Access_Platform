import { useState } from "react";
import { api, explain } from "../api";
import RichText from "../RichText";
import SchemaTree from "./SchemaTree";

type Source = { type: string; id: string; label: string };
type Turn = { who: "you" | "assistant" | "notice"; text: string; sources?: Source[] };

const visitorId = (() => {
  try {
    const k = "sluice_visitor";
    const v = sessionStorage.getItem(k) ?? crypto.randomUUID();
    sessionStorage.setItem(k, v);
    return v;
  } catch {
    return crypto.randomUUID();
  }
})();

const STARTERS = ["What data does Sluice hold?", "How does access work?"];

export default function VisitorPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);

  async function send(text = q) {
    const question = text.trim();
    if (!question || busy) return;
    setQ("");
    setBusy(true);
    setTurns((t) => [...t, { who: "you", text: question }]);
    try {
      const r = await api<{ message: string; sources: Source[] }>("/v1/visitor/chat", { body: { question, visitor_id: visitorId } });
      setTurns((t) => [...t, { who: "assistant", text: r.message, sources: r.sources }]);
    } catch (e) {
      setTurns((t) => [...t, { who: "notice", text: explain(e) }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="app-main wide">
      <div className="chat">
      <SchemaTree onAsk={(t) => void send(t)} />
      <section className="chat-mid" aria-label="Visitor chat">
        <div className="chat-head">
          <b>Assistant</b>
          <span className="grow" /><button className="link" onClick={() => setTurns([])}>New chat</button>
        </div>
        <div className="chat-scroll" aria-live="polite">
          {turns.length === 0 && (
            <div className="chat-empty"><h2>Ask what data this platform holds</h2>
              <p className="muted" style={{ maxWidth: "56ch", marginTop: 6 }}>Visitors can view dataset metadata and descriptions only, the access to underlying records is restricted in this tier. To request data access, select Request Access in the top-right corner.</p></div>)}
          {turns.map((t, i) => t.who === "you"
            ? <div key={i} className="msg me">{t.text}</div>
            : <div key={i} className={`msg ai ${t.who === "notice" ? "notice" : ""}`}>
                <div><RichText text={t.text} /></div>
                {t.sources && t.sources.length > 0 && <div className="chips">{t.sources.map((s, j) => <span key={j} className="chip mono">{s.label}</span>)}</div>}
              </div>)}
          {busy && <div className="msg ai typing"><span className="spin" /></div>}
        </div>
        <div className="chat-in">
          {turns.length === 0 && <div className="sugg">{STARTERS.map((s) => <button key={s} className="chip btn-chip" onClick={() => void send(s)}>{s}</button>)}</div>}
          <form className="inrow" onSubmit={(e) => { e.preventDefault(); void send(); }}>
            <input className="input" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Your question" placeholder="Ask about a database, table or column, or how to get access" maxLength={2000} autoComplete="off" />
            <button className="btn primary" type="submit" disabled={busy || !q.trim()}>Ask</button>
          </form>
        </div>
      </section>
      </div>
    </main>
  );
}
