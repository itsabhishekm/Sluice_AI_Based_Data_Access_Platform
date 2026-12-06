import { useCallback, useEffect, useMemo, useState } from "react";
import { api, explain } from "../api";
import { Empty, Keys, Lab, ListSection, MasterDetail } from "./ui";
import {
  ACTION_PICK, ACTION_TEXT, COMPONENTS, OUT_TEXT, Pick, QueueItem, REASONS, Report, TIERS, STATUS_LABEL, bandOf, cap, checkName, chipFor, componentPoints, concern, drivers, fdate, firstSentence,
  ftime, headline, isWaiting, listJoin, notChecked, slaText, sortQueue, words,
} from "./logic";

const SEG = ["var(--seg1)", "var(--seg2)", "var(--seg3)", "var(--seg4)"];
export const reqId = (id: string) => `R-${id.slice(0, 4).toUpperCase()}`;

/** Every request the console lists, in the three groups the reviewer works through. */
export function useQueue(token: string) {
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const parts = await Promise.all(["submitted", "under_review", "more_info_needed", "approved", "declined"].map((s) => api<{ requests: QueueItem[] }>(`/v1/admin/access-requests?status=${s}`, { token })));
      setItems(parts.flatMap((p) => p.requests)); setError("");
    } catch (e) { setError(explain(e)); }
  }, [token]);
  useEffect(() => { void load(); }, [load]);
  return { items, error, reload: load };
}

function RequestList({ items, sel }: { items: QueueItem[]; sel: string }) {
  const row = (q: QueueItem) => {
    const sla = slaText(q.sla_due_at), waiting = isWaiting(q.status);
    return (
      <a key={q.request_id} className={`li ${sel === q.request_id ? "on" : ""}`} href={`#req-${q.request_id}`} data-id={q.request_id}>
        <span className={`idx ${bandOf(q.band)}`}>{q.risk_index === null ? "–" : Math.round(q.risk_index)}</span>
        <span className="li-b">
          <span className="li-t"><span className="mono">{reqId(q.request_id)}</span><span className="muted">{waiting ? (sla.soon ? <b className="err">{sla.late ? sla.text : "due soon"}</b> : sla.text) : STATUS_LABEL[q.status]?.toLowerCase()}</span></span>
          <b>{q.name}</b>
          <span className="li-s">{!waiting ? `${STATUS_LABEL[q.status]}. The profiler suggested: ${q.suggested_action ? (ACTION_TEXT[q.suggested_action] ?? words(q.suggested_action)).toLowerCase() : "nothing"}` : q.suggested_action ? ACTION_TEXT[q.suggested_action] ?? words(q.suggested_action) : "Not analysed yet."}</span>
        </span>
      </a>);
  };
  const need = sortQueue(items.filter((q) => isWaiting(q.status))), wait = items.filter((q) => q.status === "more_info_needed"), done = items.filter((q) => q.status === "approved" || q.status === "declined");
  return (<>
    <div className="li-title"><b>Access requests</b><span className="muted num">{need.length} open</span></div>
    <div className="li-scroll">
      <ListSection title={`NEEDS REVIEW · ${need.length}  (HIGHEST INDEX FIRST)`}>{need.map(row)}</ListSection>
      <ListSection title={`WAITING ON APPLICANT · ${wait.length}`}>{wait.map(row)}</ListSection>
      <ListSection title={`DECIDED · ${done.length}`}>{done.map(row)}</ListSection>
    </div>
    <Keys />
  </>);
}

export default function RequestScreen({ token, id, onChanged }: { token: string; id: string; onChanged: () => void }) {
  const { items, error, reload } = useQueue(token);
  const first = useMemo(() => items && sortQueue(items.filter((q) => isWaiting(q.status)))[0]?.request_id, [items]);
  const current = id || first || "";
  useEffect(() => { if (!id && first) { history.replaceState(null, "", `#req-${first}`); window.dispatchEvent(new HashChangeEvent("hashchange")); } }, [id, first]);
  if (error) return <div className="pad"><p className="alert" role="alert">{error}</p></div>;
  if (!items) return <div className="pad"><span className="spin" /></div>;
  return (
    <RequestDetail key={current} token={token} id={current} list={<RequestList items={items} sel={current} />}
      onDecided={() => { reload(); onChanged(); }} />
  );
}

function RequestDetail({ token, id, list, onDecided }: { token: string; id: string; list: React.ReactNode; onDecided: () => void }) {
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState("");
  const [allChecks, setAllChecks] = useState(false);
  const [msg, setMsg] = useState("");
  const [rerun, setRerun] = useState<"" | "waiting" | "slow">("");
  const load = useCallback(() => { if (!id) return; api<Report>(`/v1/admin/access-requests/${id}/risk-report`, { token }).then(setRep).catch((e) => setErr(explain(e))); }, [id, token]);
  useEffect(load, [load]);

  /** Ask the worker for a fresh report, then watch for it: the text agent takes about ten seconds. */
  const reprofile = async () => {
    const before = rep?.report?.generated_at ?? null;
    setMsg(""); setRerun("waiting");
    try { await api(`/v1/admin/access-requests/${id}/reprofile`, { token, method: "POST", body: {} }); } catch (e) { setRerun(""); setMsg(explain(e)); return; }
    for (let i = 0; i < 30; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      try {
        const next = await api<Report>(`/v1/admin/access-requests/${id}/risk-report`, { token });
        if ((next.report?.generated_at ?? null) !== before) { setRep(next); setRerun(""); onDecided(); return; }
      } catch { /* keep waiting */ }
    }
    setRerun("slow");
  };

  if (!id) return <MasterDetail list={list}><Empty title="Nothing to review">Every request has a decision.</Empty></MasterDetail>;
  if (err) return <MasterDetail list={list}><p className="alert" role="alert">{err}</p></MasterDetail>;
  if (!rep) return <MasterDetail list={list}><span className="spin" /></MasterDetail>;

  const r = rep.report, name = rep.applicant.name;
  const dr = r ? drivers(r) : [], pts = r ? componentPoints(r) : null, cuts = r?.band_cuts ?? [33, 66];
  const asked = `${rep.table_list.length} dataset${rep.table_list.length === 1 ? "" : "s"} (${listJoin(rep.table_list.map((t) => t.name))}) for ${rep.months} month${rep.months === 1 ? "" : "s"}.${rep.answers ? ` Goal: ${words(rep.answers.goal)}${rep.answers.goal_detail ? `, ${rep.answers.goal_detail}` : ""}.` : ""}`;
  const why = !r ? "The profiler has not finished." : dr.length ? dr.slice(0, 2).map((d) => `${d.name}: ${firstSentence(d.text).replace(/[.!?]$/, "")}.`).join(" ") : "Every check scored at or below half.";
  const advice = r?.suggested_action ? ACTION_TEXT[r.suggested_action] ?? words(r.suggested_action) : "Wait for the report.";
  const scored = r ? r.checks.filter((c) => c.status === "scored").length : 0;

  const detail = (<>
    <div className="meta mono"><b>{reqId(id)}</b><span>Access request</span>
      {r && <span className={r.band === "high" ? "err" : ""}>{cap(r.band)}, {Math.round(r.risk_index)}</span>}{r && <span>{r.confidence} confidence</span>}
      <span>{STATUS_LABEL[rep.status]}</span><a href={`#user-${rep.user_id}`}>{name}</a></div>
    <h1 className="hd">{headline(name, r)}</h1>
    <div className="sum3">
      <div><Lab mb={6}>WHAT THEY ASKED FOR</Lab><p>{asked}</p></div>
      <div><Lab mb={6}>{`WHY IT SCORES ${(r?.band ?? "").toUpperCase()}`.trim()}</Lab><p>{why}</p></div>
      <div><Lab mb={6}>SUGGESTED (ADVICE)</Lab><p>{advice}</p></div>
    </div>

    <div className="two"><div>
      {r && pts ? (<>
        <Lab mb={8}>{`HOW THE INDEX ADDS UP · ${Math.round(r.risk_index)} OF 100`}</Lab>
        <div className="ibar"><div className="ibar-in">{COMPONENTS.map((k, i) => <i key={k} style={{ width: `${pts[k]}%`, background: SEG[i] }} title={`${cap(k)} ${pts[k].toFixed(1)}`} />)}</div>
          <span className="ln" style={{ left: `${cuts[0]}%` }} /><span className="ln" style={{ left: `${cuts[1]}%` }} /></div>
        <div className="ibar-l"><span style={{ left: 0 }}>0</span><span style={{ left: `${cuts[0]}%`, transform: "translateX(-50%)" }}>Low &lt;{cuts[0]}</span><span style={{ left: `${cuts[1]}%`, transform: "translateX(-50%)" }}>High ≥{cuts[1]}</span><span style={{ right: 0 }}>100</span></div>
        <div className="leg">{COMPONENTS.map((k, i) => <FragLeg key={k} colour={SEG[i]} label={cap(k)} value={Math.round(pts[k])} />)}</div>
        {r.floor_applied && <p className="small err" style={{ marginTop: 8 }}>Verification floor applied: {r.floor_applied} could not be confirmed, so the band is at least High.</p>}
        <Lab mt={22} mb={6}>{`BIGGEST DRIVERS · ${dr.length}`}</Lab>
        {dr.length ? <table className="t2"><thead><tr><th style={{ width: 44 }}>Pts</th><th style={{ width: 150 }}>Check</th><th>What was seen</th></tr></thead>
          <tbody>{dr.map((d) => <tr key={d.key}><td className="mono err">{Math.round(d.pts)}</td><td>{d.name}</td><td>{firstSentence(d.text)}</td></tr>)}</tbody></table>
          : <p className="muted">Nothing moved the index by a point or more.</p>}
        <p className="small muted" style={{ marginTop: 8 }}><button className="link" onClick={() => setAllChecks(!allChecks)}>{allChecks ? "Hide" : "Open"} all {r.checks.length} checks</button>
          {(rep.status === "submitted" || rep.status === "under_review") && <> · <button className="link" disabled={rerun === "waiting"} onClick={() => void reprofile()}>{rerun === "waiting" ? "Re-running the profiler…" : "Re-run profiler"}</button></>}
          {rerun === "slow" && <span className="err"> The worker has not finished yet. Check that it is running, then refresh.</span>}</p>
        {allChecks && <div className="tbl-wrap" style={{ marginTop: 8 }}><table><thead><tr><th>Check</th><th>Area</th><th>Score</th><th>Evidence</th></tr></thead>
          <tbody>{COMPONENTS.flatMap((k) => [
            <tr key={k} className="grp"><td colSpan={4}>{cap(k)} {r.checks.some((c) => c.component === k && c.status === "scored")
              ? <span className="muted num">score {r.components[k]?.toFixed(2) ?? "–"}</span>
              : <span className="muted num" title="No check in this group was run, so the index uses a neutral 0.50 here">not scored · neutral {r.components[k]?.toFixed(2) ?? "0.50"}</span>}</td></tr>,
            ...r.checks.filter((c) => c.component === k).map((c) => (
              <tr key={c.check_key}><td><b>{checkName(c.check_key)}</b>{c.status === "not_checked" && <> <span className="chip warn" title="Nobody ran this check">not checked</span></>}</td>
                <td className="muted small">{c.method}</td>
                <td>{c.score === null ? <span className="muted">–</span> : <div className="score"><div className="track"><div className={`fill ${tone(k === "exposure" ? c.score : 1 - c.score)}`} style={{ width: `${Math.round(c.score * 100)}%` }} /></div><span className="num mono">{c.score.toFixed(2)}</span></div>}</td>
                <td className="small">{(c.evidence ?? []).map((e, i) => <div key={i} className={i ? "muted" : undefined}>{e.text}</div>)}</td></tr>)),
          ])}</tbody></table></div>}
      </>) : <p className="muted">No report yet. The request has not been analysed.</p>}
    </div><div>
      <Lab mb={8}>{`DATASETS ASKED FOR · ${rep.table_list.length}`}</Lab>
      <div className="yn" style={{ gridTemplateColumns: "auto 1fr", columnGap: 12 }}>{rep.table_list.map((t) => <FragRow key={t.table_id} lead={<span className={`chip tier-${t.sensitivity}`}>{t.sensitivity}</span>}><span><b className="mono">{t.database}.{t.name}</b>{t.rows ? <span className="muted small"> · {t.rows.toLocaleString("en-US")} rows</span> : null}</span></FragRow>)}</div>
      {r && <>
        <Lab mt={24} mb={8}>{`CHECKS · ${scored} OF ${r.checks.length} RUN`}</Lab>
        <div className="yn v">{r.checks.map((c) => {
          const k = c.status === "not_checked" ? "q" : concern(c.score) === "high" ? "n" : "y";
          return <FragCheck key={c.check_key} mark={k === "q" ? "–" : k === "n" ? "N" : "Y"} cls={k} name={checkName(c.check_key)} detail={c.status === "not_checked" ? "Not checked, read it yourself" : c.evidence?.[0]?.text ?? c.method} />;
        })}</div>
        {notChecked(r.checks).length > 0 && <p className="small muted" style={{ marginTop: 8 }}>Checks that were not run count as neutral. Read the matching answers yourself.</p>}
        <Lab mt={24} mb={8}>WHAT WOULD CHANGE IT</Lab>
        {r.missing_items.length ? <div className="yn w">{r.missing_items.map((m, i) => <FragRow key={i} lead={<span className="mono good">−{m.would_lower_score_by ?? 0}</span>}><span>{m.text}</span></FragRow>)}</div>
          : <p className="muted">No single missing item would move the score by a point or more.</p>}
      </>}
      {rep.answers && <>
        <Lab mt={24} mb={6}>IN THEIR WORDS</Lab>
        <blockquote>{rep.answers.why}</blockquote>
        <details className="more"><summary>All their answers</summary><dl className="kv" style={{ marginTop: 8 }}>
          <dt>Interest</dt><dd>{rep.answers.interest}</dd><dt>Purpose</dt><dd>{rep.answers.purpose}</dd>
          <dt>Linked work</dt><dd>{rep.answers.links.length ? rep.answers.links.map((l, i) => <div key={i}>{l}</div>) : "None"}</dd>
          <dt>Supervisor</dt><dd>{rep.answers.supervisor ? `${rep.answers.supervisor.name ?? ""} ${rep.answers.supervisor.email}${rep.answers.supervisor.relation ? `, ${rep.answers.supervisor.relation}` : ""}` : "None given"}</dd>
          <dt>Applicant</dt><dd>{rep.applicant.email} · {rep.applicant.organisation ?? "no organisation"} · {rep.applicant.role ?? "role not given"}</dd></dl></details></>}
    </div></div>
    <details className="more" style={{ marginTop: 22 }}><summary>Decision log · {rep.messages.length + (rep.decision ? 1 : 0) + 1}</summary>
      <ul className="tline" style={{ marginTop: 12 }}>
        {rep.decision && <li><b>Admin</b> · <span className="muted small">{ftime(rep.decision.decided_at)}</span><br />{words(rep.decision.outcome)}: {words(rep.decision.reason_code)}{rep.decision.note ? `. ${rep.decision.note}` : ""}</li>}
        {rep.messages.slice().reverse().map((m, i) => <li key={i}><b>{m.sender === "admin" ? "Admin" : "Applicant"}</b> · <span className="muted small">{ftime(m.at)}</span><br />{m.body}</li>)}
        <li><b>Applicant</b> · <span className="muted small">{ftime(rep.submitted_at)}</span><br />Submitted the access request.</li>
      </ul></details>
    {msg && <p className="alert" role="alert">{msg}</p>}
  </>);

  return <MasterDetail list={list} bar={<DecisionBar token={token} rep={rep} onDone={() => { load(); onDecided(); }} onError={setMsg} />}>{detail}</MasterDetail>;
}

/** Bar colour by how worrying a value is: only exposure is a concern when high, so the other areas are flipped before this is called. */
const tone = (concern: number) => (concern >= 0.67 ? "h" : concern >= 0.34 ? "m" : "");

function FragLeg({ colour, label, value }: { colour: string; label: string; value: number }) {
  return <><i style={{ background: colour }} /><span>{label}</span><span className="mono r">{value}</span></>;
}
function FragRow({ lead, children }: { lead: React.ReactNode; children: React.ReactNode }) { return <>{lead}{children}</>; }
function FragCheck({ mark, cls, name, detail }: { mark: string; cls: string; name: string; detail: string }) {
  return <><span className={cls}>{mark}</span><span><b>{name}</b><br /><span className="muted small" style={{ overflowWrap: "anywhere" }}>{detail}</span></span><span /></>;
}

function DecisionBar({ token, rep, onDone, onError }: { token: string; rep: Report; onDone: () => void; onError: (m: string) => void }) {
  const r = rep.report, suggested: Pick = r?.suggested_action ? ACTION_PICK[r.suggested_action] ?? "info" : "info";
  const [pick, setPick] = useState<Pick>(suggested === "narrow" ? "approve" : suggested);
  const [ticked, setTicked] = useState<string[]>(rep.table_list.map((t) => t.table_id));
  const [tier, setTier] = useState(r?.band === "low" ? TIERS[0] : r?.band === "medium" ? TIERS[1] : TIERS[2]);
  const [q, setQ] = useState(`Please explain why the work needs ${listJoin(rep.table_list.map((t) => t.name))}, and link published or code work related to your stated interest.`);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input,textarea,select") || e.metaKey || e.ctrlKey || e.altKey) return;
      const keys: Pick[] = ["approve", "info", "decline"], i = Number(e.key);
      if (i >= 1 && i <= 3) setPick(keys[i - 1]);
      else if (e.key === "n") { const el = document.querySelector<HTMLElement>("#d-n,#d-q"); if (el) { e.preventDefault(); el.focus(); } }
    };
    window.addEventListener("keydown", on); return () => window.removeEventListener("keydown", on);
  }, []);

  if (rep.status === "submitted") return <div className="muted"><span className="spin" /> The profiler is still running. The report fills in shortly.</div>;
  if (rep.status === "more_info_needed") return <div className="banner warn"><span><b>Waiting for the applicant.</b> {rep.messages.filter((m) => m.sender === "admin").at(-1)?.body ?? ""}</span></div>;
  if (rep.decision && (rep.status === "approved" || rep.status === "declined")) {
    const ok = rep.status === "approved";
    return <div className={`banner ${ok ? "good" : "crit"}`}><span><b>{ok ? (rep.decision.outcome === "approved_reduced" ? "Approved, reduced scope" : "Approved") : "Declined"}.</b> {rep.decision.note ?? words(rep.decision.reason_code)} Decided {fdate(rep.decision.decided_at)}.</span></div>;
  }

  const all = rep.table_list.length, reduced = pick === "approve" && ticked.length > 0 && ticked.length < all;
  const kind: Pick = reduced ? "narrow" : pick;
  const send = async () => {
    onError(""); setBusy(true);
    try {
      let body: Record<string, unknown>;
      if (pick === "approve") {
        if (!ticked.length) { onError("Tick at least one dataset to approve."); return; }
        body = { outcome: reduced ? "approved_reduced" : "approved", reason_code: reduced ? "reduced_scope" : "approved_as_requested", reason_note: tier, table_ids: ticked };
      } else if (pick === "info") {
        if (q.trim().length < 10) { onError("Write a specific question first."); return; }
        body = { outcome: "more_info", reason_code: "more_info", reason_note: q.trim() };
      } else {
        if (!reason) { onError("Choose a reason code."); return; }
        body = { outcome: "declined", reason_code: reason.toLowerCase().replace(/[^a-z]+/g, "_"), reason_note: note.trim() || reason };
      }
      await api(`/v1/admin/access-requests/${rep.request_id}/decision`, { token, idempotencyKey: crypto.randomUUID(), body });
      onDone();
    } catch (e) { onError(explain(e)); } finally { setBusy(false); }
  };
  const pill = (k: Pick, n: number, t: string) => <button key={k} className={`pill ${pick === k ? "on" : ""}`} onClick={() => setPick(k)}>{n} {t}{suggested === k || (k === "approve" && suggested === "narrow") ? <span className="sug"> suggested</span> : null}</button>;
  return (<>
    <div className="bar-row"><span className="muted">Decision</span>{pill("approve", 1, "Approve")}{pill("info", 2, "Ask for more information")}{pill("decline", 3, "Decline")}<span className="grow" />
      <button className="btn primary" disabled={busy} onClick={() => void send()}>{pick === "info" ? "Send to applicant" : "Record decision"}</button></div>
    <div className="bar-fields">
      {pick === "info" && <textarea className="textarea" id="d-q" rows={2} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Question for the applicant" />}
      {pick === "decline" && <><select className="select" id="d-r" value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason code"><option value="">Reason code</option>{REASONS.map((t) => <option key={t}>{t}</option>)}</select>
        <input className="input" id="d-n" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note to the applicant" aria-label="Note to the applicant" /></>}
      {pick === "approve" && <>
        <div className="row" style={{ gap: 6 }}><span className="muted small">Scope</span>{rep.table_list.map((t) => (
          <button key={t.table_id} className={`pill ${ticked.includes(t.table_id) ? "on" : ""}`} aria-pressed={ticked.includes(t.table_id)}
            onClick={() => setTicked(ticked.includes(t.table_id) ? ticked.filter((x) => x !== t.table_id) : [...ticked, t.table_id])}>{t.name}</button>))}</div>
        <select className="select" value={tier} onChange={(e) => setTier(e.target.value)} aria-label="Limits">{TIERS.map((t) => <option key={t}>{t}</option>)}</select></>}
    </div>
    <div className="muted bar-note">{OUT_TEXT[kind](pick === "approve" ? ticked.length : all)}</div>
  </>);
}
export { chipFor };
