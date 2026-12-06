import { useCallback, useEffect, useState } from "react";
import { api, explain } from "../api";
import AccessForm from "./AccessForm";
import RequestStatus from "./RequestStatus";
import ViewsPanel, { useMyViews } from "./ViewsPanel";

import AssistantPanel from "./AssistantPanel";
import { MyRequest } from "./RequestStatus";

type Tab = "request" | "views" | "analyse";
const STATUS_CHIP: Record<string, [string, string]> = { approved: ["Approved", "good"], submitted: ["Submitted", "info"], under_review: ["Under review", "info"], more_info_needed: ["Needs reply", "warn"], declined: ["Declined", "crit"] };

export default function ResearcherPage({ token }: { token: string }) {
  const [tab, setTab] = useState<Tab>("request");
  const [viewId, setViewId] = useState("");
  const [msg, setMsg] = useState("");
  const [building, setBuilding] = useState(false);
  const [mine, setMine] = useState<{ request: MyRequest | null; can_submit: boolean } | null>(null);
  const [again, setAgain] = useState(false);
  const loadMine = useCallback(() => { api<{ request: MyRequest | null; can_submit: boolean }>("/v1/me/access-request", { token }).then((r) => { setMine(r); setAgain(false); }).catch((e) => setMsg(explain(e))); }, [token]);
  useEffect(loadMine, [loadMine]);
  const data = useMyViews(token);
  const approved = !!data.tables && data.tables.length > 0;
  const status = mine?.request ? STATUS_CHIP[mine.request.status] : undefined;
  const lock = <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true" style={{ marginLeft: 6 }}><rect x="3" y="7" width="10" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M5 7V5a3 3 0 016 0v2" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
  const gated = (title: string, text: string) => (<><div className="page-head"><div><h1>{title}</h1></div></div><div className="card empty"><h2>Available after approval</h2><p>{text}</p><button className="btn primary" onClick={() => setTab("request")}>See my request</button></div></>);
  const open = (id: string) => { setViewId(id); setTab("analyse"); };

  return (
    <>
      <nav id="nav" aria-label="Sections">
        <button className="nav-i" aria-current={tab === "request" ? "page" : undefined} onClick={() => setTab("request")}><span>Access requests</span>{status && <span className={`chip ${status[1]}`} style={{ marginLeft: 8, fontSize: 11 }}>{status[0]}</span>}</button>
        <button className={`nav-i ${approved ? "" : "locked"}`} aria-current={tab === "views" ? "page" : undefined} onClick={() => setTab("views")}><span>Views</span>{!approved && lock}</button>
        <button className={`nav-i ${approved ? "" : "locked"}`} aria-current={tab === "analyse" ? "page" : undefined} onClick={() => setTab("analyse")}><span>Data assistant</span>{!approved && lock}</button>
      </nav>
      <main className={`app-main ${(tab === "analyse" && approved) || (tab === "views" && building) ? "wide" : ""}`} aria-label="Researcher workspace">
        {tab === "request" && (<>
          <div className="page-head"><div><h1>Request access</h1><p>Tell us what you will do with the data. An admin reviews every request.</p></div></div>
          {mine !== null && !mine.request && <div className="banner good" role="status"><span>Your account is ready. You cannot see any data until a reviewer approves the request below, so fill it in now.</span></div>}
          {mine === null ? <span className="spin" /> : mine.request && !again
            ? <RequestStatus token={token} req={mine.request} canSubmit={mine.can_submit} onChange={() => { loadMine(); void data.reload(); }} onRedeclare={() => setAgain(true)} />
            : <AccessForm token={token} mode={mine.request ? "redeclare" : "initial"} onDone={loadMine} />}
        </>)}
        {tab === "views" && (approved ? <ViewsPanel token={token} data={data} onOpenAssistant={open} onBuilding={setBuilding} /> : gated("Views", "Once an admin approves your request, you preview sample rows, pick columns and confirm a view. Sluice then creates an API bound to that view, and the data assistant opens on it."))}
        {tab === "analyse" && (approved ? <AssistantPanel token={token} data={data} viewId={viewId} onViews={() => setTab("views")} onEdit={() => setTab("views")} onPick={setViewId} /> : gated("Data assistant", "The data assistant opens on a view you have confirmed. It can only see that view, never the whole dataset."))}
        {msg && <p className="alert" role="alert">{msg}</p>}
      </main>
    </>
  );
}
