import { useEffect, useState } from "react";
import AdminPage from "./pages/AdminPage";
import ResearcherPage from "./pages/ResearcherPage";
import SignIn, { AuthMode } from "./pages/SignIn";
import VisitorPage from "./pages/VisitorPage";
import { api } from "./api";
import { firstName } from "./format";
import { Session, isExpired, restore, save } from "./session";

type Theme = "light" | "dark";
const systemTheme = (): Theme => (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light");
const savedTheme = (): Theme | null => { try { const t = localStorage.getItem("sluice-theme"); return t === "light" || t === "dark" ? t : null; } catch { return null; } };

export default function App() {
  const [session, setSession] = useState<Session | null>(() => restore());
  const [auth, setAuth] = useState<AuthMode | null>(null);   // which sign-in card is open, if any
  const [theme, setTheme] = useState<Theme>(() => savedTheme() ?? systemTheme());

  const update = (s: Session | null) => { save(s); setSession(s); setAuth(null); };

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("sluice-theme", theme); } catch { /* storage can be blocked; the theme still applies */ }
  }, [theme]);

  // Sign out by itself when the token runs out, instead of failing on the next click.
  useEffect(() => {
    if (!session) return;
    const t = setTimeout(() => update(null), Math.max(0, session.expiresAt - Date.now() - 5000));
    return () => clearTimeout(t);
  }, [session]);

  const live = session && !isExpired(session) ? session : null;
  const [name, setName] = useState<string | null>(null);   // first name for the header; "Signed in" shows until it arrives or if the profile has none
  useEffect(() => {
    setName(null);
    if (!live) return;
    let off = false;
    api<{ name: string | null }>("/v1/auth/me", { token: live.token }).then((r) => { if (!off) setName(firstName(r.name)); }).catch(() => { /* the header just keeps "Signed in" */ });
    return () => { off = true; };
  }, [live?.token]);
  const role = live?.role ?? "visitor";
  return (
    <>
      <header className="top">
        <div className="brand">Sluice</div>
        <span className="chip acc" aria-label="Current role">{role === "admin" ? "Admin" : role === "researcher" ? "Researcher" : "Visitor"}</span>
        <div className="spacer" />
        <button className="btn sm theme" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Switch between light and dark background">
          {theme === "dark" ? "☀ Light" : "☾ Dark"}
        </button>
        {live
          ? <span className="who"><span className="muted small" title="Signed in">{name ?? "Signed in"}</span><button className="btn sm" onClick={() => update(null)}>Sign out</button></span>
          : <span className="who">
              <button className="btn sm" onClick={() => setAuth(auth === "signin" ? null : "signin")}>Log in</button>
              <button className="btn primary sm" onClick={() => setAuth(auth === "register" ? null : "register")}>Request access</button></span>}
      </header>
      {!live && auth && <main className="app-main"><SignIn mode={auth} onMode={setAuth} onSignedIn={update} onClose={() => setAuth(null)} /></main>}
      {!live && !auth && <VisitorPage />}
      {live?.role === "researcher" && <ResearcherPage token={live.token} />}
      {live?.role === "admin" && <AdminPage token={live.token} />}
    </>
  );
}
