import { useEffect, useState } from "react";
import { api, explain } from "../api";
import { History } from "./FlagScreen";
import { Empty } from "./ui";
import { AdminView, TIER_WORD, cap, diffVersions } from "./logic";

/** Source databases, the view, its API and who uses it, drawn left to right like the prototype. */
function Lineage({ v }: { v: AdminView }) {
  const last = v.versions[v.versions.length - 1], live = v.status === "ready", W = 960, rowH = 15;
  const by = new Map<string, typeof last.columns>();
  last.columns.forEach((c) => by.set(c.table, [...(by.get(c.table) ?? []), c]));
  const nodes = [...by.entries()].map(([id, cols]) => { const shown = cols.slice(0, 7); return { id, cols, shown, more: cols.length - shown.length, h: 44 + rowH * shown.length + (cols.length > shown.length ? rowH : 0), y: 0 }; });
  const gap = 14, total = nodes.reduce((s, n) => s + n.h, 0) + gap * (nodes.length - 1), top0 = 64, H = Math.max(top0 + total + 20, 250);
  let y = top0; nodes.forEach((n) => { n.y = y; y += n.h + gap; });
  const vy = top0 + (total - 112) / 2, vx = 340, vw = 210, my = vy + 56, ax = 612, aw = 150, cx = 812, cw = 132;
  const lab = { fontSize: 11, fontWeight: 600, fill: "var(--muted)" } as const;
  const edge = (x1: number, y1: number, x2: number, y2: number, k: string) => <path key={k} d={`M${x1} ${y1}C${(x1 + x2) / 2} ${y1} ${(x1 + x2) / 2} ${y2} ${x2} ${y2}`} fill="none" style={{ stroke: "var(--muted)", strokeWidth: 1.25 }} markerEnd="url(#la)" />;
  const box = (x: number, yy: number, w: number, h: number, o: { fill?: string; stroke?: string; sw?: number; dash?: boolean } = {}) =>
    <rect x={x} y={yy} width={w} height={h} rx={8} style={{ fill: o.fill ?? "var(--surface)", stroke: o.stroke ?? "var(--line)", strokeWidth: o.sw ?? 1 }} strokeDasharray={o.dash ? "4 4" : undefined} />;
  const owner = v.owner.name.length > 17 ? v.owner.name.split(" ")[0] : v.owner.name;
  return (
    <div className="card flat" style={{ padding: "12px 14px" }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={`Lineage of ${v.name}: ${nodes.map((n) => n.id).join(", ")} to view, API, researcher and data assistant`}>
        <defs><marker id="la" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10z" style={{ fill: "var(--muted)" }} /></marker></defs>
        <text x={16} y={22} style={lab}>SOURCE DATABASES</text><text x={vx} y={22} style={lab}>VIEW</text><text x={ax} y={22} style={lab}>API</text><text x={cx} y={22} style={lab}>USED BY</text>
        {nodes.map((n) => (<g key={n.id}>{box(16, n.y, 250, n.h)}
          <text x={28} y={n.y + 20} fontSize={13} fontWeight={600} style={{ fill: "var(--ink)" }}>{n.id}</text>
          <text x={28} y={n.y + 35} fontSize={11} style={{ fill: "var(--muted)" }}>{n.cols.length} of {v.table_sizes?.[n.id] ?? n.cols.length} columns used</text>
          {n.shown.map((c, i) => <text key={c.name} x={28} y={n.y + 54 + rowH * i} fontSize={11} fontFamily="var(--mono)" style={{ fill: c.tier >= 3 ? "var(--crit)" : "var(--ink)" }}>{c.name + (c.tier >= 3 ? "  sensitive" : "")}</text>)}
          {n.more > 0 && <text x={28} y={n.y + 54 + rowH * n.shown.length} fontSize={11} style={{ fill: "var(--muted)" }}>+ {n.more} more</text>}
          {edge(266, n.y + n.h / 2, vx, my, `e${n.id}`)}</g>))}
        <g>{box(vx, vy, vw, 112, { stroke: live ? "var(--accent)" : "var(--line)", sw: live ? 2 : 1, fill: live ? "var(--accent-soft)" : "var(--surface)" })}
          <text x={vx + 14} y={vy + 24} fontSize={13} fontWeight={600} fontFamily="var(--mono)" style={{ fill: "var(--ink)" }}>{v.name}</text>
          <text x={vx + 14} y={vy + 44} fontSize={12} style={{ fill: "var(--ink)" }}>Version {last.version} of {v.versions.length}</text>
          <text x={vx + 14} y={vy + 62} fontSize={12} style={{ fill: "var(--ink)" }}>{last.columns.length} columns</text>
          <text x={vx + 14} y={vy + 80} fontSize={12} style={{ fill: "var(--ink)" }}>Row limit {last.row_limit.toLocaleString("en-US")}</text>
          <text x={vx + 14} y={vy + 98} fontSize={12} style={{ fill: "var(--muted)" }}>{live ? "Active" : "Inactive"}</text></g>
        {edge(vx + vw, my, ax, my, "api")}
        <g>{box(ax, my - 34, aw, 68, { dash: !live })}
          <text x={ax + 12} y={my - 12} fontSize={13} fontWeight={600} style={{ fill: "var(--ink)" }}>{live ? "Active API" : "API revoked"}</text>
          <text x={ax + 12} y={my + 6} fontSize={11} fontFamily="var(--mono)" style={{ fill: "var(--muted)" }}>{live ? "Key sluice_····" : "Key revoked"}</text>
          <text x={ax + 12} y={my + 24} fontSize={11} style={{ fill: "var(--muted)" }}>Rejects other columns</text></g>
        {edge(ax + aw, my, cx, my - 44, "r1")}{edge(ax + aw, my, cx, my + 44, "r2")}
        <g>{box(cx, my - 74, cw, 60)}<text x={cx + 12} y={my - 50} fontSize={13} fontWeight={600} style={{ fill: "var(--ink)" }}>Researcher</text><text x={cx + 12} y={my - 32} fontSize={11} style={{ fill: "var(--muted)" }}>{owner}</text></g>
        <g>{box(cx, my + 14, cw, 60)}<text x={cx + 12} y={my + 38} fontSize={13} fontWeight={600} style={{ fill: "var(--ink)" }}>Data assistant</text><text x={cx + 12} y={my + 56} fontSize={11} style={{ fill: "var(--muted)" }}>Sees this view only</text></g>
      </svg>
    </div>);
}

export default function ViewsScreen({ token, id }: { token: string; id: string }) {
  const [views, setViews] = useState<AdminView[] | null>(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(id);
  const [table, setTable] = useState("all");
  useEffect(() => { api<{ views: AdminView[] }>("/v1/admin/views", { token }).then((r) => setViews(r.views)).catch((e) => setErr(explain(e))); }, [token]);
  useEffect(() => { if (id) setSel(id); }, [id]);
  if (err) return <p className="alert" role="alert">{err}</p>;
  if (!views) return <span className="spin" />;
  const tablesOf = (v: AdminView) => [...new Set(v.versions[v.versions.length - 1].columns.map((c) => c.table))];
  const all = [...new Set(views.flatMap(tablesOf))].sort();
  const shown = table === "all" ? views : views.filter((v) => tablesOf(v).includes(table));
  const open = shown.find((v) => v.view_id === sel) ?? shown[0];
  return (<>
    <div className="page-head"><div><h1>Views</h1><p>Pick a database to see every view built on it. Open a view for its lineage and history.</p></div></div>
    <div className="row" style={{ gap: 6, marginBottom: 16 }}>{[["all", "All databases", views.length] as const, ...all.map((t) => [t, t, views.filter((v) => tablesOf(v).includes(t)).length] as const)].map(([k, n, c]) => (
      <button key={k} className={`pill ${table === k ? "on" : ""}`} onClick={() => setTable(k)}>{n} <span className="num">{c}</span></button>))}</div>
    {!shown.length ? <Empty title="No views yet">A view appears here once a researcher confirms one.</Empty> : (<>
      <div className="tbl-wrap"><table><thead><tr><th>View</th><th>Researcher</th><th>Databases</th><th className="r">{table === "all" ? "Columns" : "Columns here"}</th><th>Version</th><th>Status</th></tr></thead>
        <tbody>{shown.map((v) => { const l = v.versions[v.versions.length - 1]; return (
          <tr key={v.view_id} className={`click ${open?.view_id === v.view_id ? "sel" : ""}`} onClick={() => setSel(v.view_id)}>
            <td><b className="mono">{v.name}</b>{v.open_flags > 0 && <> <span className="chip warn">{v.flag_id ? `F-${v.flag_id.slice(0, 4).toUpperCase()}` : `${v.open_flags} flag${v.open_flags > 1 ? "s" : ""}`}</span></>}</td>
            <td><a href={`#user-${v.owner.user_id}`}>{v.owner.name}</a></td><td>{tablesOf(v).map((t) => <span key={t} className="chip" style={{ marginRight: 4 }}>{t}</span>)}</td>
            <td className="num r">{table === "all" ? l.columns.length : l.columns.filter((c) => c.table === table).length}</td><td>v{l.version}</td><td><span className={`chip ${v.status === "ready" ? "good" : ""}`}>{v.status === "ready" ? "Active" : "Inactive"}</span></td></tr>); })}</tbody></table></div>
      {open && <>
        <h2 style={{ margin: "28px 0 4px" }}>{open.name}</h2>
        <p className="muted small" style={{ marginBottom: 12 }}>Where this view gets its data and who uses it. Red column names are sensitive.{open.flag_id && <> <a href={`#drift-${open.flag_id}`}>Open linked flag F-{open.flag_id.slice(0, 4).toUpperCase()}</a></>}</p>
        <Lineage v={open} />
        <h3 style={{ margin: "24px 0 8px" }}>Version history</h3>
        <p className="muted small" style={{ marginBottom: 10 }}>Every version with its diff and sensitivity change. Growth is measured from the first version, so repeated small edits still show up.</p>
        <Growth v={open} />
        <History versions={open.versions} />
      </>}
    </>)}
  </>);
}

function Growth({ v }: { v: AdminView }) {
  const max = Math.max(...v.versions.map((x) => x.columns.length), 1), bw = 76, H = 84, y0 = 104, W = Math.max(260, v.versions.length * bw + 30);
  return (
    <div className="card flat" style={{ marginBottom: 14 }}><h3>Cumulative growth</h3><p className="small muted" style={{ margin: "4px 0 8px" }}>Columns in each version, from the first save.</p>
      <svg viewBox={`0 0 ${W} 128`} width="100%" style={{ maxWidth: W * 1.4 }} role="img" aria-label={`Columns per version: ${v.versions.map((x) => `v${x.version} has ${x.columns.length}`).join(", ")}`}>
        <line x1="16" x2={W - 8} y1={y0} y2={y0} style={{ stroke: "var(--line)" }} />
        {v.versions.map((x, i) => {
          const cnt: Record<number, number> = { 1: 0, 2: 0, 3: 0 }; x.columns.forEach((c) => { cnt[c.tier] = (cnt[c.tier] ?? 0) + 1; });
          let y = y0; const bx = 24 + i * bw;
          return <g key={x.version}>{([[1, "var(--c-low)"], [2, "var(--c-mod)"], [3, "var(--c-sens)"]] as const).map(([t, col]) => { const h = (cnt[t] / max) * H; if (!h) return null; y -= h; return <rect key={t} x={bx} y={y} width={44} height={h} fill={col} />; })}
            <text x={bx + 22} y={y - 5} textAnchor="middle" fontSize="12" fontWeight="600" style={{ fill: "var(--ink)" }}>{x.columns.length}</text>
            <text x={bx + 22} y="120" textAnchor="middle" fontSize="12" style={{ fill: "var(--muted)" }}>v{x.version}</text></g>;
        })}</svg>
      <div className="row small muted" style={{ gap: 14 }}>{[1, 2, 3].map((t) => <span key={t}><span className="zone" style={{ background: t === 1 ? "var(--c-low)" : t === 2 ? "var(--c-mod)" : "var(--c-sens)" }} />{cap(TIER_WORD[t])}</span>)}<span>Columns per version</span></div>
    </div>);
}
export { diffVersions };
