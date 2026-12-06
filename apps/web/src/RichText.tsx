import { Fragment } from "react";

export type Block = { kind: "p"; text: string } | { kind: "ul"; items: string[] } | { kind: "table"; head: string[]; rows: string[][] };

const cells = (line: string) => line.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const isRow = (line: string) => line.includes("|") && cells(line).length >= 2;
const isSeparator = (line: string) => /^[\s|:-]+$/.test(line) && line.includes("-");

/** The few bits of markdown the assistant uses: paragraphs, "- " bullets, tables (rows of cells split by |), **bold** and `code`. Anything else is plain text. */
export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (isRow(line) && !isSeparator(line)) {            // two or more consecutive rows with the same number of cells make a table
      const width = cells(line).length;
      let j = i, rows: string[][] = [];
      while (j < lines.length && (isSeparator(lines[j]) || (isRow(lines[j]) && cells(lines[j]).length === width))) {
        if (!isSeparator(lines[j])) rows.push(cells(lines[j]));
        j++;
      }
      if (rows.length >= 2) { blocks.push({ kind: "table", head: rows[0], rows: rows.slice(1) }); i = j - 1; continue; }
    }
    const bullet = /^[-*•]\s+(.*)$/.exec(line);
    const last = blocks[blocks.length - 1];
    if (bullet) {
      if (last?.kind === "ul") last.items.push(bullet[1]);
      else blocks.push({ kind: "ul", items: [bullet[1]] });
    } else blocks.push({ kind: "p", text: line });
  }
  return blocks;
}

/** Splits a line into plain, bold and code pieces. Returns [text, style] pairs. */
export function inline(text: string): [string, "" | "b" | "c"][] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).filter(Boolean).map((s): [string, "" | "b" | "c"] =>
    s.startsWith("**") && s.endsWith("**") && s.length > 4 ? [s.slice(2, -2), "b"] : s.startsWith("`") && s.endsWith("`") && s.length > 2 ? [s.slice(1, -1), "c"] : [s, ""]);
}

const Line = ({ text }: { text: string }) => (
  <>{inline(text).map(([s, k], i) => (k === "b" ? <strong key={i}>{s}</strong> : k === "c" ? <code key={i}>{s}</code> : <Fragment key={i}>{s}</Fragment>))}</>
);

/** Renders assistant text with bold and bullets, as React elements (never as HTML), so nothing in the text can inject markup. */
export default function RichText({ text }: { text: string }) {
  return (
    <>{parseBlocks(text).map((b, i) => b.kind === "table"
      ? <table key={i} className="rt" style={{ borderCollapse: "collapse", margin: "8px 0", fontSize: "0.95em" }}>
          <thead><tr>{b.head.map((h, j) => <th key={j} style={{ textAlign: "left", padding: "4px 14px 4px 0", borderBottom: "1px solid #c9ccd1" }}><Line text={h} /></th>)}</tr></thead>
          <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k} style={{ padding: "3px 14px 3px 0" }}><Line text={c} /></td>)}</tr>)}</tbody></table>
      : b.kind === "ul"
      ? <ul key={i} style={{ margin: "6px 0", paddingLeft: 20 }}>{b.items.map((it, j) => <li key={j} style={{ margin: "3px 0" }}><Line text={it} /></li>)}</ul>
      : <div key={i} style={{ margin: i ? "6px 0 0" : 0 }}><Line text={b.text} /></div>)}</>
  );
}
