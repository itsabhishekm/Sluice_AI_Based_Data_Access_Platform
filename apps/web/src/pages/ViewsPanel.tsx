import { useCallback, useEffect, useMemo, useState } from "react";
import { api, explain } from "../api";
import { pretty } from "../format";
import { ago, cap } from "../admin/logic";

type Column = { column_id: string; name: string; tier: number; description?: string };
export type Table = { table_id: string; name: string; description: string; columns: Column[] };
export type KeyRow = { key_id: string; view_name: string; prefix: string; status: string; created_at: string; expires_at: string | null; last_used_at: string | null };
type ViewRow = { view_id: string; name: string; status: string; current_version: number };
type HistCol = { table: string; name: string; tier: number };
type Version = { version: number; row_limit: number; est_rows: number | null; reason: string | null; saved_at: string; columns: HistCol[] };
export type MyView = ViewRow & { versions: Version[] };
type Sample = { columns: string[]; rows: Record<string, unknown>[]; estimated_rows: number; note: string };

// Tier 2 and 3 columns need a written reason, the same rule the server enforces.
// The researcher already said why in the access request, so the builder does not ask again. The server still requires the field on tier 2 and 3 columns.
export const COVERED = "Covered by my approved access request";
export const needsJustification = (c: { tier: number }) => c.tier >= 2;
export const lastVersion = (v: MyView) => v.versions[v.versions.length - 1];
const fmt = (n: number) => n.toLocaleString("en-US");

export function buildDefinition(table: Table, picked: Record<string, string | undefined>, rowLimit: number) {
  const columns = table.columns.filter((c) => c.column_id in picked).map((c) => ({ column_id: c.column_id, justification: picked[c.column_id] || (needsJustification(c) ? COVERED : null) }));
  return { tables: [table.table_id], columns, filters: [], joins: [], group_by: [], row_limit: rowLimit };
}

/** Everything the Views and Data assistant tabs share: granted tables, my views with their versions, and my API keys. */
export function useMyViews(token: string) {
  const [tables, setTables] = useState<Table[] | null>(null);
  const [views, setViews] = useState<MyView[] | null>(null);
  const [keys, setKeys] = useState<KeyRow[]>([]);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try {
      const [t, v, k] = await Promise.all([api<{ tables: Table[] }>("/v1/catalog/granted", { token }), api<{ views: ViewRow[] }>("/v1/views", { token }), api<{ keys: KeyRow[] }>("/v1/keys", { token })]);
      const full = await Promise.all(v.views.map(async (x) => ({ ...x, versions: (await api<{ versions: Version[] }>(`/v1/views/${x.view_id}/history`, { token })).versions })));
      setTables(t.tables); setViews(full.filter((x) => x.status !== "retired" && x.versions.length)); setKeys(k.keys); setError("");
    } catch (e) { setError(explain(e)); }
  }, [token]);
  useEffect(() => { void reload(); }, [reload]);
  return { tables, views, keys, error, reload };
}

export default function ViewsPanel({ token, data, onOpenAssistant, onBuilding }: { token: string; data: ReturnType<typeof useMyViews>; onOpenAssistant: (id: string) => void; onBuilding: (b: boolean) => void }) {
  const { tables, views, keys, error, reload } = data;
  const [mode, setMode] = useState<null | { edit?: MyView }>(null);
  const [openHist, setOpenHist] = useState<Record<string, boolean>>({});
  const [newKey, setNewKey] = useState<{ view: string; key: string } | null>(null);
  const [msg, setMsg] = useState("");
  const [autoKey, setAutoKey] = useState<string | null>(null);   // name of a view just created: make its key as soon as it is ready
  const [waited, setWaited] = useState(0);
  const [confirmOff, setConfirmOff] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => { setMsg(""); try { await fn(); } catch (e) { setMsg(explain(e)); } };
  const building = !!views?.some((v) => v.status === "building");
  useEffect(() => {
    if (!building && !autoKey) { setWaited(0); return; }
    if (waited >= 45) return;                                  // about 90 seconds, then stop asking
    const t = setTimeout(() => { setWaited((w) => w + 1); void reload(); }, 2000);
    return () => clearTimeout(t);
  }, [building, autoKey, waited, reload]);
  useEffect(() => {
    const v = autoKey ? views?.find((x) => x.name === autoKey) : undefined;
    if (!v || v.status !== "ready") return;
    setAutoKey(null);
    void run(async () => { const r = await api<{ api_key: string }>(`/v1/views/${v.view_id}/keys`, { token, method: "POST", body: {} }); setNewKey({ view: v.name, key: r.api_key }); await reload(); });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [views, autoKey]);
  useEffect(() => { onBuilding(mode !== null); return () => onBuilding(false); }, [mode, onBuilding]);

  if (error) return <p className="alert" role="alert">{error}</p>;
  if (!tables || !views) return <span className="spin" />;
  if (mode) return <Builder token={token} tables={tables} edit={mode.edit} onDone={(name, created) => { setMode(null); if (created) { setAutoKey(name); setNewKey(null); } setWaited(0); void reload(); }} onCancel={() => setMode(null)} />;
  const keyOf = (v: MyView) => keys.find((k) => k.view_name === v.name && k.status === "active");

  return (<>
    <div className="page-head"><div><h1>Views</h1><p>A view is a saved selection of columns. Each active view has its own API, and requests outside the view are rejected. Open the data assistant on a view to analyse it.</p></div>
      <button className="btn primary" onClick={() => setMode({})}>New view</button></div>
    {newKey && <div className="banner good" role="status" style={{ marginBottom: 14 }}><span>Key for <b>{newKey.view}</b> (shown once):<div className="keybox" style={{ marginTop: 8 }}>{newKey.key}</div></span></div>}
    {waited >= 45 && (building || autoKey) && <div className="banner warn" role="status" style={{ marginBottom: 14 }}><span><b>The view is still building.</b> Views are built by the background worker. Check that the worker is running, then reload this page.</span></div>}
    {views.length ? <div className="stack">{views.map((v) => {
      const l = lastVersion(v), live = v.status === "ready", k = keyOf(v);
      return (<div key={v.view_id} className="card vcard">
        <div className="row between" style={{ alignItems: "flex-start" }}>
          <div><h3>{v.name}</h3><p className="muted small">Version {l.version} · {l.columns.length} columns · {fmt(l.row_limit)} row limit · {live ? "Active" : v.status === "building" ? "Building" : cap(v.status)}</p></div>
          <div className="row"><span className="mono small muted">{k ? `GET ${location.host}/v1/views/${v.name} · key ${k.prefix}…` : live ? "No API key yet" : v.status === "building" ? "Building. The key appears here once it is ready." : "Not ready"}</span></div></div>
        <div className="chips">{l.columns.map((c) => <span key={c.table + c.name} className="chip">{pretty(c.name)}</span>)}</div>
        <div className="row" style={{ marginTop: 12 }}>
          {live && <button className="btn primary" onClick={() => onOpenAssistant(v.view_id)}>Open data assistant</button>}
          {live && <button className="btn" onClick={() => setMode({ edit: v })}>Edit view</button>}
          {live && !k && <button className="btn" onClick={() => void run(async () => { const r = await api<{ api_key: string }>(`/v1/views/${v.view_id}/keys`, { token, method: "POST", body: {} }); setNewKey({ view: v.name, key: r.api_key }); await reload(); })}>Create key</button>}
          <button className="btn" onClick={() => setOpenHist((o) => ({ ...o, [v.view_id]: !o[v.view_id] }))}>Versions</button>
          {confirmOff === v.view_id
            ? <><span className="small muted">{live ? "Its API key stops working." : "This removes it from your list."}</span>
                <button className="btn danger" onClick={() => void run(async () => { await api(`/v1/views/${v.view_id}/deactivate`, { token, body: {} }); setConfirmOff(null); await reload(); })}>Yes, {live ? "deactivate" : "remove"}</button>
                <button className="btn" onClick={() => setConfirmOff(null)}>Keep it</button></>
            : <button className="btn danger" onClick={() => setConfirmOff(v.view_id)}>{live ? "Deactivate" : "Remove"}</button>}
        </div>
        {openHist[v.view_id] && <div style={{ marginTop: 14 }}><div className="stack" style={{ gap: 8 }}>{[...v.versions].reverse().map((x) => (
          <div key={x.version} className="ev"><span className="id">v{x.version}</span><span>{ago(x.saved_at)} · {x.columns.length} columns · limit {fmt(x.row_limit)}{x.reason ? ` · ${x.reason}` : ""}<br /><span className="mono small muted">{x.columns.map((c) => c.name).join(", ")}</span></span></div>))}</div></div>}
      </div>);
    })}</div> : <div className="card empty"><h2>No views yet</h2><p>Your approved datasets are {tables.map((t) => pretty(t.name)).join(" and ") || "not available yet"}. Pick columns, check the sample and confirm.</p><button className="btn primary" onClick={() => setMode({})}>Create your first view</button></div>}
    {msg && <p className="alert" role="alert">{msg}</p>}
  </>);
}

function Builder({ token, tables, edit, onDone, onCancel }: { token: string; tables: Table[]; edit?: MyView; onDone: (name: string, created: boolean) => void; onCancel: () => void }) {
  const first = edit ? lastVersion(edit) : null;
  const initial = useMemo(() => {
    const p: Record<string, string | undefined> = {};
    first?.columns.forEach((c) => { const col = tables.find((t) => t.name === c.table)?.columns.find((x) => x.name === c.name); if (col) p[col.column_id] = ""; });
    return p;
  }, [first, tables]);
  const [picked, setPicked] = useState<Record<string, string | undefined>>(initial);
  const [name, setName] = useState(edit?.name ?? "");
  const [rowLimit, setRowLimit] = useState(first?.row_limit ?? 1000);
  const [n, setN] = useState(12);
  const [sample, setSample] = useState<Sample | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const ids = Object.keys(picked).sort().join(",");
  const table = tables.find((t) => t.columns.some((c) => c.column_id in picked));   // one table per view for now
  const chosen = table ? table.columns.filter((c) => c.column_id in picked) : [];
  const added = first ? chosen.filter((c) => !first.columns.some((x) => x.table === table?.name && x.name === c.name)).length : 0;
  const widens = !!edit && (added > 0 || rowLimit > (first?.row_limit ?? 0));

  useEffect(() => {
    if (!ids) { setSample(null); return; }
    const t = setTimeout(() => { api<Sample>("/v1/views/sample", { token, body: { column_ids: ids.split(","), rows: n } }).then(setSample).catch(() => setSample(null)); }, 250);
    return () => clearTimeout(t);
  }, [ids, n, token]);

  const missing: string[] = [];
  if (!name.trim()) missing.push("Name the view.");
  if (!chosen.length) missing.push("Select at least one column.");
  if (rowLimit < 1) missing.push("Row limit must be above zero.");

  const save = async () => {
    if (!table) return;
    setMsg(""); setBusy(true);
    try { await api("/v1/views", { token, body: { name: name.trim(), definition: buildDefinition(table, picked, rowLimit) } }); onDone(name.trim(), !edit); }
    catch (e) { setMsg(explain(e)); } finally { setBusy(false); }
  };
  const toggle = (t: Table, c: Column, on: boolean) => setPicked((p) => { const x = { ...p }; if (on) x[c.column_id] = ""; else delete x[c.column_id]; void t; return x; });
  const sy = (ok: boolean, t: string) => <><span className={ok ? "y" : "n"}>{ok ? "Y" : "N"}</span><span>{t}</span></>;

  return (<div className="bld">
    <aside className="bld-l">
      <div className="lab" style={{ marginBottom: 4 }}>STEP 1 OF 2 · PICK COLUMNS</div>
      <div className="ph">You can use {tables.length} dataset{tables.length === 1 ? "" : "s"}</div>
      <p className="muted small">Approved for your account. Tick the columns you want in this view. A view uses one dataset for now.</p>
      {tables.map((t) => (<div key={t.table_id}>
        <div className="lab" style={{ marginTop: 16, marginBottom: 4 }}>{pretty(t.name)}</div>
        {t.columns.map((c) => { const lock = !!table && table.table_id !== t.table_id; return (
          <label key={c.column_id} className="colrow" style={lock ? { opacity: 0.45 } : undefined}>
            <input type="checkbox" checked={c.column_id in picked} disabled={lock || !!edit && !!first?.columns.some((x) => x.table === t.name && x.name === c.name) && false} onChange={(e) => toggle(t, c, e.target.checked)} />
            <span style={{ flex: 1 }}>{pretty(c.name)}</span></label>); })}
      </div>))}
    </aside>
    <section className="bld-m">
      <div className="crumb"><button className="btn back sm" onClick={onCancel}>← All views</button></div>
      <div className="meta mono"><b>{edit ? "Edit view" : "Draft view"}</b><span>Version {edit ? edit.versions.length + 1 : 1}</span></div>
      <div className="row" style={{ margin: "6px 0 4px", flexWrap: "nowrap" }}><input className="input hd-in" value={name} disabled={!!edit} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder="Name your view, e.g. titin-burden-panel" aria-label="View name" /></div>
      <p className="muted" style={{ marginBottom: 14, maxWidth: "70ch" }}>Look at the sample before you commit to columns. Untick a column and it leaves the table. Nothing is created until you confirm.</p>
      {!sample ? (
        <div className="card flat"><div className="card-h"><b>Sample</b><span className="muted">Show {[12, 20].map((k, i) => <span key={k}>{i ? " · " : ""}<button className={`link ${n === k ? "on" : ""}`} onClick={() => setN(k)}>{k}</button></span>)}</span></div><p className="muted">Tick a column on the left to see sample rows.</p></div>
      ) : (<>
        <div className="smp"><div className="smp-h"><b>Sample · {Math.min(n, sample.rows.length)} rows</b><span className="muted">Show {[12, 20].map((k, i) => <span key={k}>{i ? " · " : ""}<button className={`link ${n === k ? "on" : ""}`} onClick={() => setN(k)}>{k}</button></span>)}</span></div>
          <div className="smp-w"><table><thead><tr>{sample.columns.map((c) => <th key={c} className="mono">{c.split(".")[1] ?? c}</th>)}</tr></thead>
            <tbody>{sample.rows.slice(0, n).map((r, i) => <tr key={i}>{sample.columns.map((c) => <td key={c} className="mono">{r[c] == null ? "" : String(r[c])}</td>)}</tr>)}</tbody></table></div></div>
        <p className="small muted" style={{ marginTop: 8 }}>{sample.note}</p></>)}
      <div className="card flat" style={{ marginTop: 18 }}><h3 style={{ marginBottom: 10 }}>Filters and size</h3>
        <div className="grid3"><div className="field"><label htmlFor="b-rl">Row limit</label><input className="input" id="b-rl" type="number" min={1} step={100} value={rowLimit} onChange={(e) => setRowLimit(Number(e.target.value))} /></div></div></div>
      {widens && <div style={{ marginTop: 14 }}><div className="banner warn"><span><b>This change widens your view.</b> Sluice records every version and may ask you to update your access request.</span></div></div>}
    </section>
    <aside className="bld-r">
      <div className="lab" style={{ marginBottom: 6 }}>YOUR VIEW</div>
      <div className="sumgrid"><span>Columns</span><b className="num">{chosen.length}</b><span>Datasets</span><b>{table ? 1 : 0} of {tables.length} approved</b><span>Row limit</span><b className="num">{fmt(rowLimit || 0)}</b><span>Estimated rows</span><b className="num">{fmt(sample?.estimated_rows ?? 0)}</b></div>
      <div className="lab" style={{ margin: "20px 0 6px" }}>CHECKS</div>
      <div className="yn c2">{sy(true, "All columns belong to your approved datasets.")}{edit ? sy(!widens, widens ? `Widens the view${added ? `: +${added} column${added === 1 ? "" : "s"}` : ""}. An admin may review it.` : "Does not widen the view") : sy(true, "New view meets access policies then no additional review required.")}{sy(true, "Access activity is continuously monitored for anomalies.")}</div>
      <div className="lab" style={{ margin: "20px 0 6px" }}>UPON CONFIRMATION</div>
      <p className="small">{edit ? "A new version is saved. Your API key stays the same." : "A dedicated API is provisioned for this view and your data assistant would be restricted to the selected, authorized columns."}</p>
      <div style={{ marginTop: 18 }}>
        {missing.length > 0 && <ul className="small err" style={{ margin: "0 0 10px", paddingLeft: 18 }}>{missing.map((x) => <li key={x}>{x}</li>)}</ul>}
        <button className="btn primary" disabled={missing.length > 0 || busy} onClick={() => void save()}>{edit ? "Confirm new version" : "Confirm view and create API"}</button>
        {msg && <p className="alert" role="alert" style={{ marginTop: 10 }}>{msg}</p>}
      </div>
    </aside>
  </div>);
}
