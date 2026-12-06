import { useEffect, useState } from "react";
import Assistant from "../admin/Assistant";
import FlagScreen from "../admin/FlagScreen";
import RequestScreen from "../admin/RequestScreen";
import { UserDetail, UsersList } from "../admin/UsersScreen";
import ViewsScreen from "../admin/ViewsScreen";
import { useRoute } from "../admin/route";

const NAV = [["requests", "Access requests"], ["drift", "Drift"], ["collusion", "Collusion"], ["users", "Users"], ["views", "Views"]] as const;
const GROUP: Record<string, string> = { req: "requests", requests: "requests", drift: "drift", collusion: "collusion", user: "users", users: "users", views: "views" };
// Screens that fill the window with a list and a detail pane, and so need no page padding.
const WIDE = new Set(["req", "requests", "drift", "collusion"]);

/** The admin console: a row of tabs, then a list and detail pane for requests and flags, and an assistant that stays on every page. */
export default function AdminPage({ token }: { token: string }) {
  const route = useRoute();
  const [open, setOpen] = useState(false);
  const [wide, setWide] = useState(false);
  const [counts, setCounts] = useState<{ requests: number; drift: number; collusion: number }>({ requests: 0, drift: 0, collusion: 0 });
  const [tick, setTick] = useState(0);
  const group = GROUP[route.name] ?? "requests";

  useEffect(() => {
    let live = true;
    const count = async (path: string) => { try { return (await (await fetch(path, { headers: { Authorization: `Bearer ${token}` } })).json()) as Record<string, unknown[]>; } catch { return {}; } };
    void (async () => {
      const [a, b, d, c] = await Promise.all([count("/v1/admin/access-requests?status=submitted"), count("/v1/admin/access-requests?status=under_review"), count("/v1/admin/flags?kind=drift"), count("/v1/admin/flags?kind=collusion")]);
      if (live) setCounts({ requests: (a.requests?.length ?? 0) + (b.requests?.length ?? 0), drift: (d.flags as { status: string }[] | undefined)?.filter((f) => f.status !== "monitoring").length ?? 0, collusion: (c.flags as { status: string }[] | undefined)?.filter((f) => f.status !== "monitoring").length ?? 0 });
    })();
    return () => { live = false; };
  }, [token, tick]);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === "/" && !t.closest("input,textarea,select") && !e.metaKey && !e.ctrlKey) { e.preventDefault(); setOpen(true); }
      if ((e.key === "j" || e.key === "k") && !t.closest("input,textarea,select") && !e.metaKey && !e.ctrlKey && !e.altKey) {
        const items = [...document.querySelectorAll<HTMLAnchorElement>(".ms-list .li")], i = items.findIndex((x) => x.classList.contains("on")), n = items[i + (e.key === "j" ? 1 : -1)];
        if (n) { e.preventDefault(); location.hash = n.getAttribute("href")!.slice(1); }
      }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", on); return () => window.removeEventListener("keydown", on);
  }, []);

  // The stylesheet makes room for the panel through two classes on the page body.
  useEffect(() => {
    document.body.classList.toggle("assist-open", open); document.body.classList.toggle("assist-wide", open && wide);
    return () => document.body.classList.remove("assist-open", "assist-wide");
  }, [open, wide]);

  const refresh = () => setTick((n) => n + 1);
  const screen = (() => {
    switch (route.name) {
      case "drift": return <FlagScreen token={token} kind="drift" id={route.id} onChanged={refresh} />;
      case "collusion": return <FlagScreen token={token} kind="collusion" id={route.id} onChanged={refresh} />;
      case "users": return <UsersList token={token} />;
      case "user": return <UserDetail token={token} id={route.id} />;
      case "views": return <ViewsScreen token={token} id={route.id} />;
      default: return <RequestScreen token={token} id={route.name === "req" ? route.id : ""} onChanged={refresh} />;
    }
  })();

  return (
    <>
      <nav id="nav" aria-label="Sections">
        {NAV.map(([k, label]) => {
          const n = (counts as Record<string, number>)[k];
          return <a key={k} className="nav-i" href={`#${k}`} aria-current={group === k ? "page" : undefined}><span>{label}</span>{n ? <span className="badge">{n}</span> : null}</a>;
        })}
        <span className="sp" /><span className="chip">Admin only</span>
      </nav>
      <main id="main" className={WIDE.has(route.name) ? "wide" : ""} aria-label="Admin console">{screen}</main>
      {!open && <button id="assist-tab" onClick={() => setOpen(true)} aria-label="Open assistant"><span>Assistant</span><i /></button>}
      <Assistant token={token} route={route} open={open} wide={wide} onClose={() => setOpen(false)} onWide={() => setWide(!wide)} />
    </>
  );
}
