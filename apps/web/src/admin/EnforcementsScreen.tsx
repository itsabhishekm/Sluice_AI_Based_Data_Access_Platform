import { useCallback, useEffect, useState } from "react";
import { api, explain } from "../api";
import { Enf, Shadow, enforcementActions, shadowNeedsReview } from "./logic";

/** Follow-ups to confirmed flags. One admin asks, a different admin approves, and only then does anything happen to the user. */
export default function EnforcementsScreen({ token }: { token: string }) {
  const [enfs, setEnfs] = useState<Enf[] | null>(null);
  const [shadow, setShadow] = useState<Shadow[]>([]);
  const [msg, setMsg] = useState("");
  const load = useCallback(async () => {
    try {
      setEnfs((await api<{ enforcements: Enf[] }>("/v1/admin/enforcements", { token })).enforcements);
      setShadow((await api<{ versions: Shadow[] }>("/v1/admin/collusion/shadow", { token })).versions);
    } catch (e) { setMsg(explain(e)); }
  }, [token]);
  useEffect(() => { void load(); }, [load]);
  const act = async (e: Enf, a: "approve" | "reject" | "lift") => {
    setMsg("");
    try {
      if (a === "lift") await api(`/v1/admin/enforcements/${e.enforcement_id}/lift`, { token, method: "POST", body: {} });
      else await api(`/v1/admin/enforcements/${e.enforcement_id}/approve`, { token, body: { approve: a === "approve" } });
      await load();
    } catch (x) { setMsg(explain(x)); }
  };
  return (
    <div className="stack lg">
      <div className="page-head"><div><h1>Enforcements</h1><p>Follow-ups to confirmed flags. The admin who asked cannot approve their own request.</p></div></div>
      {!enfs ? <span className="spin" /> : enfs.length === 0 ? <div className="card empty"><h2>No enforcements</h2><p>A confirmed drift or collusion flag can ask for a throttle or a suspension. It appears here for a second admin.</p></div> : (
        <div className="tbl-wrap"><table><thead><tr><th>Action</th><th>Status</th><th>User</th><th>Reason</th><th /></tr></thead>
          <tbody>{enfs.map((e) => (
            <tr key={e.enforcement_id}><td><b>{e.action}</b></td><td><span className="chip">{e.status}</span></td><td><a className="mono" href={`#user-${e.user_id}`}>{e.user_id.slice(0, 8)}</a></td><td className="small">{e.reason ?? ""}</td>
              <td><div className="row end">{enforcementActions(e).map((a) => <button key={a} className={`btn sm ${a === "reject" ? "danger" : ""}`} onClick={() => void act(e, a)}>{a}</button>)}</div></td></tr>))}</tbody></table></div>)}
      {shadow.length > 0 && (
        <div className="card" aria-label="Shadow versus live"><h3>Collusion rules: shadow versus live</h3>
          <div className="stack" style={{ marginTop: 10, gap: 8 }}>{shadow.map((x) => (
            <div key={x.config_version} className="row between"><span>Config v{x.config_version}: <b className="num">{x.disagree}</b> of <b className="num">{x.compared}</b> groups differ from live</span>
              {shadowNeedsReview(x) ? <span className="chip warn">Review before promoting</span> : <span className="chip good">Within tolerance</span>}</div>))}</div></div>)}
      {msg && <p className="alert" role="alert">{msg}</p>}
    </div>
  );
}
