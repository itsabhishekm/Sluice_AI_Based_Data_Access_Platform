import { useEffect, useState } from "react";
import { api } from "../api";
import { pretty } from "../format";

export type CatColumn = { name: string; type: string; description: string | null; sensitivity: string };
export type CatTable = { name: string; description: string | null; record_grain: string | null; example_questions: string[]; row_estimate: number | null; active: boolean; sensitivity: string; columns: CatColumn[] };
export type CatDb = { name: string; description: string | null; active: boolean; tables: CatTable[] };

/** Short label for a size, never an exact count. */
export const sizeLabel = (n: number | null) => (n == null ? "" : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M rows` : n >= 1e3 ? `${Math.round(n / 1e3)}k rows` : `${n} rows`);

/** Visitors browse the shape of the data: databases, tables, columns. Descriptions only, never values. */
export default function SchemaTree(_props: { onAsk?: (q: string) => void }) {
  const [dbs, setDbs] = useState<CatDb[] | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [failed, setFailed] = useState(false);
  useEffect(() => { api<{ databases: CatDb[] }>("/v1/visitor/catalog").then((r) => setDbs(r.databases)).catch(() => setFailed(true)); }, []);
  const toggle = (k: string) => setOpen((o) => ({ ...o, [k]: !o[k] }));
  return (
    <aside className="chat-l" aria-label="Data explorer">
      <h3>Explore the data</h3>
      <p className="muted small">Descriptions only. Click a table to see its columns.</p>
      {failed && <p className="err">The catalog could not be loaded.</p>}
      {dbs === null && !failed && <span className="spin" />}
      <div className="tree">
        {dbs?.map((db) => (
          <div key={db.name} className="tn db">
            <div className="tr"><button className="tl" aria-expanded={!!open[db.name]} onClick={() => toggle(db.name)}>
              <span className="ic">{open[db.name] ? "▾" : "▸"}</span><span className="nm"><b>{pretty(db.name)}</b></span><span className="mt">{db.tables.length} tables</span>
              {db.description && <span className="ds">{db.description}</span>}</button></div>
            {open[db.name] && <div className="tc">{db.tables.map((t) => {
              const k = `${db.name}.${t.name}`;
              return (
                <div key={k} className="tn">
                  <div className="tr"><button className="tl" aria-expanded={!!open[k]} onClick={() => toggle(k)}>
                    <span className="ic">{open[k] ? "▾" : "▸"}</span>
                    <span className="nm"><span className={`sd ${t.active ? "on" : ""}`} title={t.active ? "Available" : "Not available"} /><b>{pretty(t.name)}</b></span>
                    <span className="mt">{sizeLabel(t.row_estimate)}</span>
                    {t.description && <span className="ds">{t.description}</span>}</button></div>
                  {open[k] && <div className="tc">
                    {t.columns.map((c) => (
                      <div key={c.name} className="tr"><span className="tl col"><span className="ic">·</span><span className="nm">{pretty(c.name)}</span>
                        {c.description && <span className="ds">{c.description}</span>}</span></div>))}
                  </div>}
                </div>);
            })}</div>}
          </div>))}
      </div>
    </aside>
  );
}
