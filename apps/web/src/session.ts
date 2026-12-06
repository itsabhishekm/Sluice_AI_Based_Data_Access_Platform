// The signed-in session. The token lives in sessionStorage so a refresh keeps you signed in, and closing the tab signs you out.
import { api } from "./api";

export type Session = { token: string; role: "researcher" | "admin"; userId: string; expiresAt: number };
const KEY = "sluice.session";

export async function signIn(email: string, password: string, now = Date.now()): Promise<Session> {
  const r = await api<{ access_token: string; role: Session["role"]; user_id: string; expires_in: number }>("/v1/auth/login", { body: { email, password } });
  return { token: r.access_token, role: r.role, userId: r.user_id, expiresAt: now + r.expires_in * 1000 };
}

export async function register(email: string, password: string, now = Date.now()): Promise<Session> {
  const r = await api<{ access_token: string; role: Session["role"]; user_id: string; expires_in: number }>("/v1/auth/register", { body: { email, password } });
  return { token: r.access_token, role: r.role, userId: r.user_id, expiresAt: now + r.expires_in * 1000 };
}

export const MIN_PASSWORD = 12;
/** What is wrong with a new account's details, before anything is sent. The server checks again. */
export function signUpProblem(email: string, password: string, again: string): string {
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())) return "Enter a valid email address.";
  if (password.length < MIN_PASSWORD) return `Use at least ${MIN_PASSWORD} characters for the password.`;
  if (password !== again) return "The two passwords do not match.";
  return "";
}

export const isExpired = (s: Session, now = Date.now()) => s.expiresAt <= now + 5000;   // treat the last 5 seconds as expired

export function save(s: Session | null): void {
  try { if (s) sessionStorage.setItem(KEY, JSON.stringify(s)); else sessionStorage.removeItem(KEY); } catch { /* storage can be blocked */ }
}

export function restore(now = Date.now()): Session | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as Session;
    if (typeof s.token !== "string" || !["researcher", "admin"].includes(s.role) || typeof s.expiresAt !== "number") return null;
    return isExpired(s, now) ? null : s;
  } catch { return null; }
}
