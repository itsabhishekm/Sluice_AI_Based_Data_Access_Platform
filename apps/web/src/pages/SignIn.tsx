import { useEffect, useState } from "react";
import { ApiFailure, explain } from "../api";
import { DEV_TOOLS, fetchDemoLogins, pickLogin, sampleNewAccount } from "../demo";
import { Session, register, signIn, signUpProblem } from "../session";

export type AuthMode = "signin" | "register";

/** Log in with an email and password, or create an account. A new account goes straight to the access request form. */
export default function SignIn({ mode, onMode, onSignedIn, onClose }: { mode: AuthMode; onMode: (m: AuthMode) => void; onSignedIn: (s: Session) => void; onClose: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const isNew = mode === "register";
  useEffect(() => {     // Escape closes the window
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  const problem = isNew ? signUpProblem(email, password, again) : "";
  const switchTo = (m: AuthMode) => { setMsg(""); setPassword(""); setAgain(""); onMode(m); };
  const fillNew = () => { setMsg(""); const a = sampleNewAccount(); setEmail(a.email); setPassword(a.password); setAgain(a.password); };
  const fillLogin = async (role: "researcher" | "admin") => {
    setMsg("");
    try {
      const l = pickLogin(await fetchDemoLogins(), role);
      if (!l) { setMsg("No demo accounts are saved yet. Run: python scripts/demo_mock.py --yes"); return; }
      setEmail(l.email); setPassword(l.password);
    } catch { setMsg("Could not read the saved demo logins. This works only when the API runs with SLUICE_ENV=dev and the mock data has been seeded."); }
  };
  return (
    <form className="card signin stack" aria-label={isNew ? "Create account" : "Log in"} onSubmit={async (e) => {
      e.preventDefault(); setMsg(""); setBusy(true);
      try { onSignedIn(isNew ? await register(email.trim(), password) : await signIn(email.trim(), password)); setPassword(""); setAgain(""); }
      catch (err) { setMsg(err instanceof ApiFailure && ["unauthenticated", "email_taken", "bad_request"].includes(err.error.code) ? err.error.message : explain(err)); }
      finally { setBusy(false); }
    }}>
      <div className="row"><span className="grow" /><button type="button" className="btn sm" onClick={onClose} aria-label="Close">✕ Close</button></div>
      <div className="seg" role="tablist" aria-label="Log in or create an account">
        <button type="button" role="tab" aria-selected={!isNew} className={!isNew ? "on" : ""} onClick={() => switchTo("signin")}>Log in</button>
        <button type="button" role="tab" aria-selected={isNew} className={isNew ? "on" : ""} onClick={() => switchTo("register")}>New here? Create account</button>
      </div>
      <div><h2>{isNew ? "Create your account" : "Log in"}</h2>
        <p className="muted small" style={{ marginTop: 4 }}>{isNew ? "Start with an email and a password. Next you will fill in the access request, which a reviewer checks before you can see any data." : "Use your Sluice account."}</p></div>
      <div className="field"><label htmlFor="si-email">Email</label>
        <input id="si-email" className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required /></div>
      <div className="field"><label htmlFor="si-pw">Password{isNew && <span className="op">At least 12 characters</span>}</label>
        <input id="si-pw" className="input" type="password" autoComplete={isNew ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
      {isNew && <div className="field"><label htmlFor="si-pw2">Repeat the password</label>
        <input id="si-pw2" className="input" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required /></div>}
      {isNew && email && password && problem && <p className="muted small" role="status">{problem}</p>}
      <button className="btn primary" type="submit" disabled={busy || !email || !password || (isNew && !!problem)}>
        {busy ? "Please wait…" : isNew ? "Create account and continue" : "Log in"}</button>
      {DEV_TOOLS && (isNew
        ? <div className="row"><button type="button" className="btn sm" onClick={fillNew}>Fill with a new demo account</button></div>
        : <div className="row"><button type="button" className="btn sm" onClick={() => void fillLogin("researcher")}>Fill researcher login</button>
            <button type="button" className="btn sm" onClick={() => void fillLogin("admin")}>Fill admin login</button></div>)}
      {msg && <p className="err" role="alert">{msg}</p>}
    </form>
  );
}
