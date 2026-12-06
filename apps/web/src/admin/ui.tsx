import { ReactNode } from "react";
import { STATUS_CLS, STATUS_LABEL } from "./logic";

export const Lab = ({ children, mt, mb }: { children: ReactNode; mt?: number; mb?: number }) => <div className="lab" style={{ marginTop: mt, marginBottom: mb }}>{children}</div>;
export const StatusChip = ({ s }: { s: string }) => <span className={`chip ${STATUS_CLS[s] ?? ""}`}>{STATUS_LABEL[s] ?? s}</span>;
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => <div className="card empty"><h2>{title}</h2>{children && <p>{children}</p>}</div>;

/** The console's two-pane frame: a list on the left, the open item on the right and, when there is one, a decision bar pinned to the bottom. */
export function MasterDetail({ list, children, bar }: { list: ReactNode; children: ReactNode; bar?: ReactNode }) {
  return (
    <div className="ms">
      <aside className="ms-list" aria-label="List">{list}</aside>
      <section className="ms-detail"><div className="ms-body" id="ms-body">{children}</div>{bar && <div className="ms-bar">{bar}</div>}</section>
    </div>
  );
}
export const ListSection = ({ title, children }: { title: string; children: ReactNode }) => <><div className="lab sec">{title}</div>{children}</>;
export const Keys = () => <div className="kbd"><span className="mono">j</span> <span className="mono">k</span> move &nbsp; <span className="mono">1&ndash;5</span> decide &nbsp; <span className="mono">n</span> note &nbsp; <span className="mono">/</span> assistant</div>;

export function Chevron({ open }: { open: boolean }) {
  return <svg className={`cv ${open ? "o" : ""}`} viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="M6 3l5 5-5 5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}
