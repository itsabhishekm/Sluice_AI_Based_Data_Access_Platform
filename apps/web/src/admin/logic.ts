// Pure helpers for the admin console: no React, so they can be tested on their own.

export type QueueItem = { request_id: string; email: string; name: string; status: string; submitted_at: string; sla_due_at: string; band: string | null; risk_index: number | null; suggested_action: string | null };
export type Check = { check_key: string; component: string; status: "scored" | "not_checked"; score: number | null; method: string; evidence?: { kind: string; text: string; ref?: string | null }[] };
export type TableInfo = { table_id: string; name: string; database: string; sensitivity: string; rows: number | null };
export type Report = {
  request_id: string; status: string; months: number; tables: string[]; table_list: TableInfo[]; user_id: string; submitted_at: string; sla_due_at: string;
  applicant: { email: string; name: string; organisation: string | null; role: string | null };
  answers: null | { interest: string; why: string; purpose: string; goal: string; goal_detail: string | null; links: string[]; works_indirect: boolean; supervisor: { name: string | null; email: string; relation: string | null } | null };
  messages: { sender: string; body: string; at: string }[];
  decision: null | { outcome: string; reason_code: string; note: string | null; decided_at: string };
  report: null | {
    risk_index: number; band: string; confidence: string; floor_applied: string | null; suggested_action: string | null; generated_at: string | null;
    weights: Record<string, number> | null; band_cuts: number[] | null;
    components: Record<Component, number | null>; missing_items: { text?: string; would_lower_score_by?: number }[]; checks: Check[];
  };
};

export type Component = "consistency" | "verification" | "exposure" | "specificity";
export const COMPONENTS: Component[] = ["consistency", "verification", "exposure", "specificity"];
export const DEFAULT_WEIGHTS: Record<Component, number> = { consistency: 0.25, verification: 0.3, exposure: 0.25, specificity: 0.2 };
export const DEFAULT_CUTS = [33, 66];

export const cap = (s: string | null | undefined) => (s ? s[0].toUpperCase() + s.slice(1) : "");
export const words = (s: string) => s.replace(/_/g, " ");
export const slug = (n: string) => n.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
export const CHECK_NAME: Record<string, string> = {
  interest_to_intent: "Interest to intent", intent_to_data: "Intent to data", knowledge_to_interest: "Knowledge to interest", knowledge_to_intent: "Knowledge to intent",
  domain_consistency: "Domain consistency", authorship_links: "Authorship and links", identity_affiliation: "Identity and affiliation", text_specificity: "Text specificity", text_consistency: "Text consistency", duplication: "Duplication",
};
export const checkName = (k: string) => CHECK_NAME[k] ?? cap(words(k));

/** Chip colour for a band or level, whichever case the server used. */
export const chipFor = (l: string | null | undefined) => ({ low: "good", medium: "warn", high: "crit", mild: "info" } as Record<string, string>)[(l ?? "").toLowerCase()] ?? "";
/** The three shades the list uses for its index number and its dot. */
export const bandOf = (l: string | null | undefined): "hi" | "md" | "lo" => ({ high: "hi", medium: "md" } as Record<string, "hi" | "md">)[(l ?? "").toLowerCase()] ?? "lo";

export const STATUS_LABEL: Record<string, string> = {
  submitted: "Submitted", under_review: "Under review", more_info_needed: "More information needed", approved: "Approved", declined: "Declined", expired: "Expired",
  open: "Open", monitoring: "Monitoring", in_review: "In review", closed: "Closed",
};
export const STATUS_CLS: Record<string, string> = { submitted: "info", under_review: "acc", more_info_needed: "warn", approved: "good", declined: "crit", expired: "", open: "acc", monitoring: "info", in_review: "acc", closed: "" };

export const isWaiting = (status: string) => status === "submitted" || status === "under_review";
export const H = 3600e3;
export const hoursLeft = (due: string, now = Date.now()) => Math.round((new Date(due).getTime() - now) / H);
export const slaText = (due: string, now = Date.now()): { text: string; late: boolean; soon: boolean } => {
  const h = hoursLeft(due, now);
  return h >= 0 ? { text: `${h} h left`, late: false, soon: h < 8 } : { text: `Overdue ${-h} h`, late: true, soon: true };
};
export const ago = (iso: string, now = Date.now()) => { const h = Math.round((now - new Date(iso).getTime()) / H); return h < 1 ? "just now" : h < 48 ? `${h} h ago` : `${Math.round(h / 24)} d ago`; };
export const fdate = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "");
export const ftime = (iso: string | null) => (iso ? new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");
export const listJoin = (a: string[]) => (a.length <= 1 ? a.join("") : `${a.slice(0, -1).join(", ")} and ${a[a.length - 1]}`);
export const firstSentence = (t: string) => { const m = t.match(/^.*?[.!?](\s|$)/); return (m ? m[0] : t).trim(); };

/** Highest index first, so the person who needs attention most is at the top. Ties go to whoever has waited longest. */
export const sortQueue = (q: QueueItem[]) => [...q].sort((a, b) => (b.risk_index ?? -1) - (a.risk_index ?? -1) || a.sla_due_at.localeCompare(b.sla_due_at));
export const notChecked = (checks: Check[]) => checks.filter((c) => c.status === "not_checked");
/** 0.33 and 0.66 mirror the band cut-offs. Every component scores more concern as it rises, as the profiler defines them. */
export const concern = (v: number | null): "unknown" | "low" | "medium" | "high" => (v === null ? "unknown" : v < 0.34 ? "low" : v < 0.67 ? "medium" : "high");

/** How many index points each part of the report adds. The four parts add up to the index (before any verification floor). */
export function componentPoints(r: NonNullable<Report["report"]>): Record<Component, number> {
  const w = r.weights ?? DEFAULT_WEIGHTS, total = COMPONENTS.reduce((s, k) => s + (w[k] ?? 0), 0) || 1, out = {} as Record<Component, number>;
  COMPONENTS.forEach((k) => {
    const v = r.components[k] ?? 0.5, bad = k === "exposure" ? v : 1 - v;
    out[k] = (100 * (w[k] ?? 0) * bad) / total;
  });
  return out;
}

export type Driver = { key: string; name: string; pts: number; text: string };
/** The checks that moved the index most, with what was seen. A check that was never run cannot be a driver. */
export function drivers(r: NonNullable<Report["report"]>, n = 3): Driver[] {
  const w = r.weights ?? DEFAULT_WEIGHTS, total = COMPONENTS.reduce((s, k) => s + (w[k] ?? 0), 0) || 1;
  return r.checks.filter((c) => c.status === "scored" && c.score !== null).map((c) => {
    const group = r.checks.filter((x) => x.component === c.component && x.status === "scored").length || 1;
    const bad = c.component === "exposure" ? c.score! : 1 - c.score!;
    return { key: c.check_key, name: checkName(c.check_key), pts: (100 * (w[c.component as Component] ?? 0) * bad) / total / group, text: c.evidence?.[0]?.text ?? `Scored ${c.score!.toFixed(2)} by ${c.method}.` };
  }).filter((d) => d.pts >= 1).sort((a, b) => b.pts - a.pts).slice(0, n);
}

export type Pick = "approve" | "narrow" | "info" | "decline";
export const ACTION_PICK: Record<string, Pick> = { approve_standard: "approve", approve_staged: "approve", hold_or_reduce: "info", decline_with_reason: "decline" };
export const ACTION_TEXT: Record<string, string> = {
  approve_standard: "Approve with standard limits.", approve_staged: "Approve in stages, or ask one targeted question.",
  hold_or_reduce: "Hold for more information, approve a reduced scope, or decline with a reason.", decline_with_reason: "Little could be verified. Decline with a reason, or ask for proof first.",
};
export const REASONS = ["Failed verification", "Purpose contradicts the requested data", "Not enough evidence", "Other"];
export const TIERS = ["Standard limits", "Staged: start narrow, widen after a review period", "Strict limits and close monitoring"];
export const OUT_TEXT: Record<Pick, (n: number) => string> = {
  approve: (n) => `Approves all ${n} dataset${n === 1 ? "" : "s"}. The applicant can build views straight away.`,
  narrow: (n) => `Approves only the ${n} dataset${n === 1 ? "" : "s"} you tick. The rest are dropped and the applicant is told why.`,
  info: () => "The applicant gets one question and the request stays open. The index re-runs on their reply.",
  decline: () => "Closes the request with a reason code and an appeal route.",
};

/** The one-line summary of a request that heads the page. */
export function headline(name: string, r: Report["report"]): string {
  if (!r) return `${name}'s request has not been analysed yet.`;
  const d = drivers(r), k = d.length;
  return r.band === "low" ? `${name}'s request is consistent. Nothing scored high.`
    : r.band === "medium" ? `${name}'s request mostly holds together, with ${k || "a few"} thing${k === 1 ? "" : "s"} to confirm.`
    : `${name}'s request has ${k || "several"} serious gap${k === 1 ? "" : "s"}${d[0] ? `: ${d[0].name.toLowerCase()}` : ""}.`;
}

// ---- flags ----
export type Evidence = { id?: string; kind?: string; text: string; refs?: Record<string, unknown> };
export type Explain = { text: string; evidence_ids?: string[] };
export type Member = { user_id: string; name: string; email: string; org: string | null; role: string | null; hub: boolean; cohort?: string | null; ties?: string; share?: number };
export type FlagSession = { n: number; when: string | null; zone: "inside" | "edge" | "outside"; note: string };
export type Flag = {
  flag_id: string; subject_id: string; level: string; status: string; rule_ids: string[]; evidence: Evidence[]; explanation: Explain[] | null; verdict: string | null; opened_at: string; config_version: number;
  user?: { user_id: string; name: string; email: string; org: string | null; role: string | null }; view_id?: string | null; view_name?: string | null;
  members?: Member[]; footprint?: { table: string; union_cells: number; band: string; breach: boolean; volume_ratio: number | null; pulls?: number[]; union?: number; limit?: number }[];
  declared?: string; compare?: [string, string, string, boolean][]; sessions?: FlagSession[]; innocent?: [string, boolean][]; purpose_note?: string;
};
export const LEVEL_ORDER: Record<string, number> = { high: 0, medium: 1, mild: 2 };
export const VERDICTS = {
  drift: [["benign", "Benign"], ["needs_redeclare", "Ask to re-declare"], ["confirmed_drift", "Confirm drift"], ["false_positive", "False positive"]],
  collusion: [["benign_collaboration", "Benign collaboration"], ["needs_declaration", "Ask to declare"], ["suspected_collusion", "Keep monitoring"], ["confirmed_collusion", "Confirm collusion"], ["false_positive", "False positive"]],
} as const;
export const OUTCOMES = { drift: VERDICTS.drift.map((v) => v[0]), collusion: VERDICTS.collusion.map((v) => v[0]) } as const;
export const VERDICT_OUT: Record<string, string> = {
  benign: "Closes the flag. No message to the user. The pattern is noted as normal for them.",
  needs_redeclare: "Closes the flag and asks the user to re-declare. Their new answers become a new profile version.",
  confirmed_drift: "Closes the flag as drift. Choose a follow-up if the user should be throttled or suspended.",
  false_positive: "Closes the flag and adds it to the labeled set so the rule can be tightened.",
  benign_collaboration: "Closes the flag. The group's similarity is marked as expected.",
  needs_declaration: "Asks the members to declare their collaboration. Once declared, their similarity counts as expected.",
  suspected_collusion: "Keeps the flag on the monitoring list. Add a note or ask for more evidence.",
  confirmed_collusion: "Closes the flag as collusion. Choose a follow-up if the members should be throttled or suspended.",
};
export const isConfirm = (v: string) => v === "confirmed_drift" || v === "confirmed_collusion";
/** What the monitor itself would lean towards, shown as advice and never applied. */
export const suggestedVerdict = (kind: "drift" | "collusion", level: string): string =>
  kind === "drift" ? (level.toLowerCase() === "mild" ? "benign" : "needs_redeclare") : (level.toLowerCase() === "high" ? "suspected_collusion" : "needs_declaration");
export const flagTitle = (f: Flag, kind: "drift" | "collusion") => (kind === "drift" ? `${f.user?.name ?? "Unknown user"}${f.user?.org ? ` · ${f.user.org}` : ""}` : `${f.members?.[0]?.org ?? "Group"} · ${f.members?.length ?? 0} accounts`);
export const flagHeadline = (f: Flag, kind: "drift" | "collusion") => f.explanation?.[0]?.text ?? f.evidence[0]?.text ?? `${cap(kind)} flag ${f.flag_id.slice(0, 8)}.`;
export const shortId = (id: string, kind: "drift" | "collusion") => `${kind === "drift" ? "F" : "C"}-${id.slice(0, 4).toUpperCase()}`;

export type Shadow = { config_version: number; compared: number; disagree: number; last_run: string };
export const shadowNeedsReview = (s: Shadow): boolean => s.compared > 0 && s.disagree / s.compared > 0.2;
export type Enf = { enforcement_id: string; user_id: string; action: string; status: string; reason: string | null };
export const enforcementActions = (e: Enf): ("approve" | "reject" | "lift")[] => (e.status === "pending" ? ["approve", "reject"] : e.status === "applied" ? ["lift"] : []);

// ---- views ----
export type ViewCol = { table: string; name: string; tier: number };
export type ViewVersion = { version: number; row_limit: number; reason: string | null; saved_at: string; columns: ViewCol[] };
export type AdminView = { view_id: string; name: string; status: string; current_version: number; owner: { user_id: string; name: string }; open_flags: number; versions: ViewVersion[]; table_sizes?: Record<string, number>; flag_id?: string | null };
const key = (c: ViewCol) => `${c.table}.${c.name}`;
/** What changed from one version to the next. Growth is read from version 1, so many small edits still add up. */
export function diffVersions(prev: ViewVersion | undefined, next: ViewVersion) {
  const had = new Set((prev?.columns ?? []).map(key)), now = new Set(next.columns.map(key));
  const add = next.columns.filter((c) => !had.has(key(c))), del = (prev?.columns ?? []).filter((c) => !now.has(key(c)));
  return { add, del, wider: !!prev && (add.length > 0 || next.row_limit > prev.row_limit), sensAdd: add.filter((c) => c.tier >= 3).length };
}
export const TIER_WORD: Record<number, string> = { 1: "low", 2: "moderate", 3: "sensitive" };

/** The three summary columns that head a flag: what happened, why it matters, and the advice. */
export function flagCopy(f: Flag, kind: "drift" | "collusion"): { l1: string; l2: string; what: string; changed: string; sug: string; suggested: string } {
  const first = f.evidence[0]?.text ?? "";
  if (kind === "drift") {
    const cmp = f.compare ?? [], ch = cmp.filter((x) => x[3]).length;
    return { l1: "WHAT THEY DECLARED", l2: "WHAT CHANGED", what: f.declared ?? "No declaration on record.", changed: cmp.length ? `${ch} of ${cmp.length} aspects changed. ${first}` : first,
      sug: f.level === "mild" ? "Keep watching. The monitor closes this if the window stays clean." : "Ask them to re-declare. Their new answers become a new profile version, and the flag closes.", suggested: suggestedVerdict(kind, f.level) };
  }
  const ms = f.members ?? [], inn = f.innocent ?? [], n = inn.filter((x) => x[1]).length, worst = [...(f.footprint ?? [])].sort((a, b) => (b.union ?? 0) - (a.union ?? 0))[0];
  const sug = n >= 3 ? `${n} of ${inn.length} innocent checks hold. This looks like an ordinary team. Mark it as expected.` : `${n} of ${inn.length} innocent checks hold. Ask the members to declare their collaboration and keep watching.`;
  return { l1: "WHAT HAPPENED", l2: "WHY IT MATTERS", sug, suggested: n >= 3 ? "benign_collaboration" : "needs_declaration",
    what: worst ? `${listJoin(ms.map((m) => m.name))} pulled ${listJoin(ms.map((m) => `${m.share ?? 0}%`))} of ${worst.table}. Together ${worst.union ?? 0}%.` : `${listJoin(ms.map((m) => m.name))} were grouped together.`,
    changed: `${worst ? `The combined limit is ${worst.limit ?? 60}%. ` : ""}${first}` };
}
