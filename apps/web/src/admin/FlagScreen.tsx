import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { api, explain } from "../api";
import { Empty, Keys, Lab, ListSection, MasterDetail, StatusChip } from "./ui";
import { AdminView, Flag, LEVEL_ORDER, flagCopy, VERDICTS, VERDICT_OUT, ViewVersion, ago, bandOf, cap, diffVersions, flagHeadline, flagTitle, fdate, isConfirm, shortId, TIER_WORD, words } from "./logic";

type Kind = "drift" | "collusion";
const NEEDS = (s: string) => s === "open" || s === "in_review";

export function useFlags(token: string, kind: Kind) {
  const [flags, setFlags] = useState<Flag[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setFlags((await api<{ flags: Flag[] }>(`/v1/admin/flags?kind=${kind}&include_closed=true`, { token })).flags); setError(""); } catch (e) { setError(explain(e)); }
  }, [token, kind]);
  useEffect(() => { setFlags(null); void load(); }, [load]);
  return { flags, error, reload: load };
}

function FlagList({ flags, kind, sel }: { flags: Flag[]; kind: Kind; sel: string }) {
  const by = (f: (s: string) => boolean) => flags.filter((x) => f(x.status)).sort((a, b) => (LEVEL_ORDER[a.level] ?? 3) - (LEVEL_ORDER[b.level] ?? 3));
  const row = (f: Flag) => (
    <a key={f.flag_id} className={`li ${sel === f.flag_id ? "on" : ""}`} href={`#${kind}-${f.flag_id}`}>
      <span className={`dot ${bandOf(f.level)} ${f.status === "monitoring" ? "mon" : ""}`} />
      <span className="li-b"><span className="li-t"><span className="mono">{shortId(f.flag_id, kind)}</span><span className="muted">{ago(f.opened_at)}</span></span>
        <b>{flagTitle(f, kind)}</b><span className="li-s">{flagHeadline(f, kind)}</span></span>
    </a>);
  const need = by(NEEDS), mon = by((s) => s === "monitoring"), closed = by((s) => s === "closed");
  return (<>
    <div className="li-title"><b>{kind === "drift" ? "Drift flags" : "Collusion flags"}</b><span className="muted num">{need.length + mon.length} open</span></div>
    <div className="li-scroll">
      {flags.length === 0 && <p className="muted pad">Nothing here.</p>}
      <ListSection title={`NEEDS REVIEW · ${need.length}`}>{need.map(row)}</ListSection>
      <ListSection title={`MONITORING · ${mon.length}`}>{mon.map(row)}</ListSection>
      <ListSection title={`CLOSED · ${closed.length}`}>{closed.map(row)}</ListSection>
    </div>
    <Keys />
  </>);
}

export default function FlagScreen({ token, kind, id, onChanged }: { token: string; kind: Kind; id: string; onChanged: () => void }) {
  const { flags, error, reload } = useFlags(token, kind);
  const first = useMemo(() => flags && [...flags].sort((a, b) => Number(!NEEDS(a.status)) - Number(!NEEDS(b.status)) || (LEVEL_ORDER[a.level] ?? 3) - (LEVEL_ORDER[b.level] ?? 3))[0]?.flag_id, [flags]);
  const known = !!flags && flags.some((f) => f.flag_id === id);   // an address left from before a reseed names a flag that no longer exists
  const current = known ? id : first || "";
  useEffect(() => { if (!known && first) { history.replaceState(null, "", `#${kind}-${first}`); window.dispatchEvent(new HashChangeEvent("hashchange")); } }, [known, first, kind]);
  if (error) return <div className="pad"><p className="alert" role="alert">{error}</p></div>;
  if (!flags) return <div className="pad"><span className="spin" /></div>;
  const list = <FlagList flags={flags} kind={kind} sel={current} />;
  const flag = flags.find((f) => f.flag_id === current);
  if (!flag) return <MasterDetail list={list}><Empty title="Nothing to review">{`There are no ${kind} flags.`}</Empty></MasterDetail>;
  return <FlagDetail key={flag.flag_id} token={token} kind={kind} flag={flag} list={list} onDone={() => { void reload(); onChanged(); }} />;
}

function FlagDetail({ token, kind, flag, list, onDone }: { token: string; kind: Kind; flag: Flag; list: React.ReactNode; onDone: () => void }) {
  const drift = kind === "drift";
  const [hl, setHl] = useState<string | null>(null);
  const [view, setView] = useState<AdminView | null>(null);
  const [showHist, setShowHist] = useState(false);
  const C = flagCopy(flag, kind);
  const suggested = C.suggested;
  const [v, setV] = useState(suggested);
  const [note, setNote] = useState("");
  const [follow, setFollow] = useState("No follow-up");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const verdicts = VERDICTS[kind];

  useEffect(() => {
    if (!drift || !flag.view_id) return;
    api<{ views: AdminView[] }>("/v1/admin/views", { token }).then((r) => setView(r.views.find((x) => x.view_id === flag.view_id) ?? null)).catch(() => undefined);
  }, [drift, flag.view_id, token]);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input,textarea,select") || e.metaKey || e.ctrlKey || e.altKey) return;
      const i = Number(e.key);
      if (i >= 1 && i <= verdicts.length && flag.status !== "closed") setV(verdicts[i - 1][0]);
      else if (e.key === "n") { const el = document.getElementById("vn"); if (el) { e.preventDefault(); el.focus(); } }
    };
    window.addEventListener("keydown", on); return () => window.removeEventListener("keydown", on);
  }, [verdicts, flag.status]);

  const cite = (ids: string[] = []) => ids.map((x) => <button key={x} className="cite" onClick={() => { setHl(x); document.getElementById(`ev-${x}`)?.scrollIntoView({ block: "nearest" }); }}>{x}</button>);
  const record = async () => {
    setMsg(""); setBusy(true);
    try {
      const { decision_id } = await api<{ decision_id: string }>(`/v1/admin/flags/${kind}/${flag.flag_id}/decision`, { token, idempotencyKey: crypto.randomUUID(), body: { outcome: v, reason_code: v, note: note.trim() || null } });
      if (isConfirm(v) && follow !== "No follow-up") {
        const users = drift ? [flag.subject_id] : (flag.members ?? []).map((m) => m.user_id);
        for (const u of users) await api("/v1/admin/enforcements", { token, body: { user_id: u, action: follow.toLowerCase(), decision_id, reason: note.trim() || v } });
      }
      onDone();
    } catch (e) { setMsg(explain(e)); } finally { setBusy(false); }
  };

  const ev = flag.evidence;
  const evList = ev.map((e, i) => { const eid = e.id ?? `E${i + 1}`; const strong = (e.refs as { strength?: string } | undefined)?.strength === "strong"; return <div key={eid} className={`ev ${hl === eid ? "hl" : ""}`} id={`ev-${eid}`}><span className="id">{eid}</span><span>{!drift && e.kind && <span className={`chip ${strong ? "crit" : ""}`} style={{ marginRight: 6 }}>{cap(e.kind)}</span>}{e.text}</span></div>; });
  const expl = flag.explanation?.length ? <ol className="expl">{flag.explanation.map((x, i) => <li key={i}>{x.text}{cite(x.evidence_ids)}</li>)}</ol> : <p className="muted">No written explanation yet. Read the evidence above.</p>;
  const headline = flagHeadline(flag, kind);

  const ZL = { inside: "Inside", edge: "Edge", outside: "Outside" } as const;
  const cmp = flag.compare ?? [];
  const body = drift ? (<>
    <Lab mb={6}>{`DECLARED, AGAINST WHAT THEY DO NOW · ${cmp.filter((x) => x[3]).length} OF ${cmp.length} CHANGED`}</Lab>
    <table className="t2"><thead><tr><th style={{ width: 170 }}>Item</th><th style={{ width: "28%" }}>Declared</th><th>Now</th><th style={{ width: 80, textAlign: "right" }} /></tr></thead>
      <tbody>{cmp.map(([a, d, n, ch]) => <tr key={a}><td className="muted">{a}</td><td>{d}</td><td className={ch ? "strong" : "muted"}>{n}</td><td style={{ textAlign: "right" }}>{ch ? <b className="err">Changed</b> : <span className="muted">Same</span>}</td></tr>)}</tbody></table>
    <div className="two" style={{ marginTop: 26 }}><div>
      {view ? <>
        <Lab mb={8}>VIEW SIZE BY VERSION · COLUMNS</Lab>
        <div className="vbars">{view.versions.map((x, i, a) => <div key={x.version}><span className="mono">{x.columns.length}</span><i style={{ height: x.columns.length * 9, background: i === a.length - 1 && a.length > 1 ? "var(--crit)" : undefined }} /><span className="muted small">Version {i + 1}</span></div>)}</div>
        <p className="small" style={{ marginTop: 8 }}>Row limit by version: {view.versions.map((x) => x.row_limit.toLocaleString("en-US")).join(", then ")}. <button className="link" onClick={() => setShowHist(!showHist)}>{showHist ? "Hide" : "Open"} view history</button></p>
        {showHist && <div style={{ marginTop: 10 }}><History versions={view.versions} /></div>}
      </> : <><Lab mb={8}>VIEW</Lab><p className="muted">No view change is linked to this flag.</p></>}
      <Lab mt={24} mb={8}>SESSIONS AGAINST THE DECLARED MAP</Lab>
      {flag.sessions?.length ? <div className="sess">{flag.sessions.map((s) => <Fragment key={s.n}><span className="mono muted">{s.n}</span><span className="muted">{fdate(s.when).replace(/, \d{4}$/, "")}</span><b className={`z-${s.zone}`}>{ZL[s.zone]}</b><span>{s.note}</span></Fragment>)}</div> : <p className="muted">No sessions have been judged against the map yet.</p>}
    </div><div>
      <Lab mb={6}>{`EVIDENCE · ${ev.length}`}</Lab>{evList}
      <Lab mt={20} mb={6}>EXPLANATION</Lab>{expl}
    </div></div></>) : (<>
    <Lab mb={6}>MEMBERS</Lab>
    <table className="t2"><thead><tr><th>Member</th><th>Cohort</th><th>Declared ties</th><th style={{ textAlign: "right" }}>Share pulled</th></tr></thead>
      <tbody>{(flag.members ?? []).map((m) => <tr key={m.user_id}><td><b><a href={`#user-${m.user_id}`}>{m.name}</a></b></td><td className="mono">{m.cohort ?? "None"}</td><td>{m.ties ?? "None declared"}</td><td className="num" style={{ textAlign: "right" }}>{m.share ?? 0}%</td></tr>)}</tbody></table>
    <div className="two" style={{ marginTop: 26 }}><div>
      <Lab mb={8}>COMBINED FOOTPRINT</Lab>
      <Footprint flag={flag} />
      <Lab mt={24} mb={8}>{`ORDINARY LAB TEAM? · ${(flag.innocent ?? []).filter((x) => x[1]).length} OF ${(flag.innocent ?? []).length} YES`}</Lab>
      <div className="yn">{(flag.innocent ?? []).map(([t, y]) => <Fragment key={t}><span className={y ? "y" : "q"}>{y ? "Y" : "N"}</span><span>{t}</span><span /></Fragment>)}</div>
      <p className="small muted" style={{ marginTop: 8 }}>A real team that forgot to declare itself gets "Needs declaration", and the members are asked to declare.</p>
    </div><div>
      <Lab mb={6}>{`EVIDENCE · ${ev.length}`}</Lab>{evList}
      <Lab mt={20} mb={6}>EXPLANATION</Lab>{expl}
      <Lab mt={20} mb={6}>SHARED PURPOSE</Lab><p className="small">{flag.purpose_note ?? "No purpose comparison is available."}</p>
    </div></div></>);

  const detail = (<>
    <div className="meta mono"><b>{shortId(flag.flag_id, kind)}</b><span>{drift ? "Drift" : "Collusion"}</span><span className={flag.level === "high" ? "err" : ""}>{cap(flag.level)}</span><span>{words(cap(flag.status))}</span>
      <span>Rules v{flag.config_version}</span>{drift && flag.view_name && <span>View {flag.view_name}</span>}{drift && flag.user && <a href={`#user-${flag.user.user_id}`}>{flag.user.name}</a>}</div>
    <h1 className="hd">{headline}</h1>
    {flag.status === "closed" && <div className="banner good" style={{ marginBottom: 16 }}><span><b>Closed. Decision: {words(flag.verdict ?? "recorded")}.</b></span></div>}
    <div className="sum3">
      <div><Lab mb={6}>{C.l1}</Lab><p>{C.what}</p></div>
      <div><Lab mb={6}>{C.l2}</Lab><p>{C.changed}</p></div>
      <div><Lab mb={6}>SUGGESTED (ADVICE)</Lab><p>{C.sug}</p></div>
    </div>
    {body}
    {msg && <p className="alert" role="alert">{msg}</p>}
  </>);

  const bar = flag.status === "closed" ? <div className="muted">This flag is closed.</div> : (<>
    <div className="bar-row"><span className="muted">Decision</span>
      {verdicts.map(([k, l], i) => <button key={k} className={`pill ${v === k ? "on" : ""}`} onClick={() => setV(k)}>{i + 1} {l}{suggested === k ? <span className="sug"> suggested</span> : null}</button>)}<span className="grow" />
      <button className="btn primary" disabled={busy} onClick={() => void record()}>Record decision</button></div>
    <div className="bar-fields"><input className="input" id="vn" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note: what did you decide, and why?" aria-label="Note" />
      {isConfirm(v) && <select className="select" value={follow} onChange={(e) => setFollow(e.target.value)} aria-label="Follow-up" style={{ maxWidth: 240 }}>{["No follow-up", "Throttle", "Suspend"].map((t) => <option key={t}>{t}</option>)}</select>}</div>
    <div className="muted bar-note">{VERDICT_OUT[v] ?? "Choose a decision."}{isConfirm(v) && follow !== "No follow-up" ? " A second admin must approve the follow-up before it applies." : ""}</div>
  </>);
  return <MasterDetail list={list} bar={bar}>{detail}</MasterDetail>;
}

/** Stacked bars: how much of each table every member pulled, with the combined limit drawn as a dark line. */
function Footprint({ flag }: { flag: Flag }) {
  const names = (flag.members ?? []).map((m) => m.name), fps = (flag.footprint ?? []).filter((x) => x.pulls);
  if (!fps.length) return <p className="muted">No per-member pulls have been recorded yet.</p>;
  return (<div><p className="muted small" style={{ marginBottom: 10 }}>Share of each table the group has pulled. The dark line is the combined limit.</p>
    <div className="row small" style={{ gap: 14, marginBottom: 12 }}>{names.map((n, i) => <span key={n}><span className="zone" style={{ background: `var(--m${i + 1})` }} />{n}</span>)}</div>
    <div className="stack">{fps.map((x) => (<div key={x.table}>
      <div className="row between small" style={{ marginBottom: 4 }}><b>{x.table}</b><span>Combined <b className="num">{x.union}%</b> of the table, limit {x.limit}% <span className={`chip ${x.breach ? "crit" : "good"}`}>{x.breach ? "Over the limit" : "Within the limit"}</span></span></div>
      <div className="fp" role="img" aria-label={`${x.table}: ${(x.pulls ?? []).map((n, i) => `${names[i]} ${n}%`).join(", ")}; limit ${x.limit}%`}><div className="fp-in">{(x.pulls ?? []).map((n, i) => <i key={i} style={{ width: `${n}%`, background: `var(--m${(i % 3) + 1})` }} title={`${names[i]} ${n}%`} />)}</div><span className="lim" style={{ left: `${x.limit}%` }} /></div></div>))}</div></div>);
}

/** Every version with what it added, so the growth is visible even when each edit was small. */
export function History({ versions }: { versions: ViewVersion[] }) {
  const rows = versions.map((x, i) => ({ x, d: diffVersions(versions[i - 1], x) })).reverse();
  return (
    <div className="tbl-wrap"><table><thead><tr><th>Version</th><th>Saved</th><th>Column changes</th><th>Row limit</th><th>Reason given</th></tr></thead>
      <tbody>{rows.map(({ x, d }) => (
        <tr key={x.version}><td><b>v{x.version}</b>{d.wider && <> <span className="chip warn">Widened</span></>}</td><td className="nowrap">{fdate(x.saved_at)}</td>
          <td>{d.add.map((c) => <div key={c.table + c.name}><span className="diff-add mono">+ {c.table}.{c.name}</span> <span className={`chip tier-${TIER_WORD[c.tier] ?? "low"}`} style={{ fontSize: 11 }}>{TIER_WORD[c.tier] ?? "low"}</span></div>)}
            {d.del.map((c) => <div key={c.table + c.name}><span className="diff-del mono">− {c.table}.{c.name}</span></div>)}
            {!d.add.length && !d.del.length && <span className="muted">No column change</span>}
            {d.sensAdd > 0 && <div className="err small">{d.sensAdd} sensitive column{d.sensAdd > 1 ? "s" : ""} added</div>}</td>
          <td className="num">{x.row_limit.toLocaleString("en-US")}</td><td>{x.reason ?? ""}</td></tr>))}</tbody></table></div>
  );
}
export { StatusChip };
