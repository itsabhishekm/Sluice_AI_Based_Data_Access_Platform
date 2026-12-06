import { useEffect, useState } from "react";
import { api, explain } from "../api";
import { Empty, StatusChip } from "./ui";
import { STATUS_LABEL, cap, fdate, words } from "./logic";

type U = { user_id: string; name: string; email: string; platform_role: string; role: string | null; org: string | null; account_status: string; request_status: string | null; open_flags: number; views: number };
type Detail = {
  user_id: string; name: string; email: string; platform_role: string; role: string | null; org: string | null; dept: string | null; account_status: string; created_at: string;
  requests: { request_id: string; status: string; kind: string; submitted_at: string; risk_index: number | null; band: string | null }[];
  grants: { table: string; expires_at: string | null }[]; views: { view_id: string; name: string; status: string; version: number }[];
  flags: { flag_id: string; kind: "drift" | "collusion"; level: string; status: string; rules: string[] }[];
};

export function UsersList({ token }: { token: string }) {
  const [rows, setRows] = useState<U[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<{ users: U[] }>("/v1/admin/users", { token }).then((r) => setRows(r.users)).catch((e) => setErr(explain(e))); }, [token]);
  return (<>
    <div className="page-head"><div><h1>Users</h1><p>Everyone Sluice holds a profile for. Open a person to see their declaration, views, grants and flags in one place.</p></div></div>
    {err && <p className="alert" role="alert">{err}</p>}
    {!rows ? <span className="spin" /> : (
      <div className="tbl-wrap"><table><thead><tr><th>Name</th><th>Organisation</th><th>Role</th><th>Request</th><th>Open flags</th><th>Views</th></tr></thead>
        <tbody>{rows.map((u) => (
          <tr key={u.user_id} className="click" onClick={() => { location.hash = `user-${u.user_id}`; }}>
            <td><b>{u.name || u.email}</b><div className="muted small">{u.email}</div></td><td>{u.org ?? ""}</td><td>{u.platform_role === "admin" ? "Admin" : cap(u.role)}</td>
            <td>{u.request_status ? <StatusChip s={u.request_status} /> : <span className="muted">No request</span>}</td>
            <td className="num">{u.open_flags || <span className="muted">None</span>}</td><td className="num">{u.views}</td></tr>))}</tbody></table></div>)}
  </>);
}

export function UserDetail({ token, id }: { token: string; id: string }) {
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<Detail>(`/v1/admin/users/${id}`, { token }).then(setD).catch((e) => setErr(explain(e))); }, [id, token]);
  if (err) return <><div className="crumb"><a className="btn back sm" href="#users">&larr; Users</a></div><Empty title="User not found" /></>;
  if (!d) return <span className="spin" />;
  const open = d.flags.filter((f) => f.status !== "closed");
  const tone = (l: string) => (l === "high" ? "crit" : l === "medium" ? "warn" : "info");
  return (<>
    <div className="crumb"><a className="btn back sm" href="#users">&larr; Users</a></div>
    <div className="page-head"><div><h1>{d.name || d.email}</h1><p>{[d.org, d.dept, d.platform_role === "admin" ? "Admin" : cap(d.role)].filter(Boolean).join(", ")}. Everything Sluice holds on this person, in one place.</p></div>
      <div className="row">{open.length ? open.map((f) => <span key={f.flag_id} className={`chip ${tone(f.level)}`}>{cap(f.level)}</span>) : <span className="chip good">No open flags</span>}</div></div>
    <div className="grid2" style={{ marginBottom: 20, alignItems: "start" }}>
      <div className="card"><h3>Account</h3><dl className="kv" style={{ marginTop: 10 }}>
        <dt>Email</dt><dd>{d.email}</dd><dt>Status</dt><dd><span className={`chip ${d.account_status === "active" ? "good" : "warn"}`}>{cap(d.account_status)}</span></dd><dt>Joined</dt><dd>{fdate(d.created_at)}</dd>
        <dt>Datasets</dt><dd>{d.grants.length ? d.grants.map((g) => <span key={g.table} className="chip mono" style={{ marginRight: 4 }}>{g.table}</span>) : <span className="muted">No active grants</span>}</dd></dl></div>
      <div className="card"><h3>Views</h3>{d.views.length ? <div className="stack" style={{ gap: 8, marginTop: 10 }}>{d.views.map((v) => (
        <div key={v.view_id} className="row between"><span><b className="mono">{v.name}</b> <span className="muted small">v{v.version}, {v.status}</span></span><a className="btn sm" href={`#views-${v.view_id}`}>History</a></div>))}</div>
        : <p className="muted small" style={{ marginTop: 8 }}>No views yet.</p>}</div>
    </div>
    <div className="stack lg">
      <div><h3 style={{ marginBottom: 8 }}>Access requests</h3>{d.requests.length ? (
        <div className="tbl-wrap"><table><thead><tr><th>Request</th><th>Kind</th><th>Status</th><th>Index</th><th>Submitted</th></tr></thead>
          <tbody>{d.requests.map((r) => <tr key={r.request_id} className="click" onClick={() => { location.hash = `req-${r.request_id}`; }}><td className="mono">R-{r.request_id.slice(0, 4).toUpperCase()}</td><td>{cap(r.kind)}</td>
            <td><span className={`chip ${r.status === "approved" ? "good" : r.status === "declined" ? "crit" : r.status === "more_info_needed" ? "warn" : "acc"}`}>{STATUS_LABEL[r.status] ?? r.status}</span></td>
            <td className="num">{r.risk_index === null ? "–" : Math.round(r.risk_index)} {r.band && <span className="muted small">{r.band}</span>}</td><td>{fdate(r.submitted_at)}</td></tr>)}</tbody></table></div>) : <p className="muted">No access requests.</p>}</div>
      <div><h3 style={{ marginBottom: 8 }}>Flags involving {d.name || d.email}</h3>{d.flags.length ? (
        <div className="tbl-wrap"><table><thead><tr><th>Flag</th><th>Type</th><th>Level</th><th>Status</th><th>Rules</th></tr></thead>
          <tbody>{d.flags.map((f) => <tr key={f.flag_id} className={`click sev ${cap(f.level)}`} onClick={() => { location.hash = `${f.kind}-${f.flag_id}`; }}><td className="mono">{f.kind === "drift" ? "F" : "C"}-{f.flag_id.slice(0, 4).toUpperCase()}</td>
            <td><span className={`chip ${f.kind === "drift" ? "acc" : ""}`}>{cap(f.kind)}</span></td><td><span className={`chip ${tone(f.level)}`}>{cap(f.level)}</span></td><td><span className="chip">{words(cap(f.status))}</span></td><td className="mono small">{f.rules.join(", ")}</td></tr>)}</tbody></table></div>)
        : <p className="muted">Nothing has been flagged for this person.</p>}</div>
    </div>
  </>);
}
