import { useEffect, useState } from "react";

export type Route = { name: string; id: string };
/** The admin console keeps its place in the address bar, so a refresh or a shared link lands on the same screen. */
export function parse(hash: string): Route {
  const r = (hash || "#requests").slice(1), i = r.indexOf("-");
  return i < 0 ? { name: r || "requests", id: "" } : { name: r.slice(0, i), id: r.slice(i + 1) };
}
export const go = (r: string) => { if (location.hash === `#${r}`) window.dispatchEvent(new HashChangeEvent("hashchange")); else location.hash = r; };
export function useRoute(): Route {
  const [r, setR] = useState<Route>(() => parse(location.hash));
  useEffect(() => { const on = () => setR(parse(location.hash)); window.addEventListener("hashchange", on); return () => window.removeEventListener("hashchange", on); }, []);
  return r;
}
