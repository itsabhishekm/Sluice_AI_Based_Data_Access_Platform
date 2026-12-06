import { describe, expect, it } from "vitest";
import { OUTCOMES, enforcementActions } from "../admin/logic";
import { ApiFailure } from "../api";
import { failedReply } from "./AssistantPanel";
import { buildDefinition, needsJustification } from "./ViewsPanel";

const table = { table_id: "t1", name: "samples", description: "", columns: [
  { column_id: "c1", name: "species", tier: 1 }, { column_id: "c2", name: "patient_name", tier: 3 }] };

describe("view builder", () => {
  it("requires a reason only for tier 2 and 3 columns", () => {
    expect(needsJustification(table.columns[0])).toBe(false);
    expect(needsJustification(table.columns[1])).toBe(true);
  });
  it("builds the definition the server expects, keeping justifications and dropping unchosen columns", () => {
    const d = buildDefinition(table, { c1: "", c2: "linkage study" }, 50);
    expect(d).toEqual({ tables: ["t1"], columns: [{ column_id: "c1", justification: null }, { column_id: "c2", justification: "linkage study" }],
      filters: [], joins: [], group_by: [], row_limit: 50 });
    expect(buildDefinition(table, { c1: "" }, 10).columns).toHaveLength(1);
  });
});

describe("flag review", () => {
  it("offers the outcomes the database accepts", () => {
    expect(OUTCOMES.drift).toContain("confirmed_drift");
    expect(OUTCOMES.collusion).toContain("suspected_collusion");
  });
  it("shows only the enforcement buttons that make sense for the status", () => {
    const e = (status: string) => ({ enforcement_id: "e", user_id: "u", action: "suspend", status, reason: null });
    expect(enforcementActions(e("pending"))).toEqual(["approve", "reject"]);
    expect(enforcementActions(e("applied"))).toEqual(["lift"]);
    expect(enforcementActions(e("lifted"))).toEqual([]);
    expect(enforcementActions(e("approved"))).toEqual([]);
  });
});

import { concern, notChecked, sortQueue } from "../admin/logic";

describe("risk report", () => {
  it("labels a score the same way the server bands it", () => {
    expect([null, 0.1, 0.34, 0.66, 0.67, 1].map(concern)).toEqual(["unknown", "low", "medium", "medium", "high", "high"]);
  });
  it("shows the riskiest request first, and unanalysed ones last", () => {
    const q = (id: string, r: number | null, sla = "2026-01-01") => ({ request_id: id, email: "", name: "", status: "under_review", submitted_at: "2025-12-30", band: null, risk_index: r, suggested_action: null, sla_due_at: sla });
    expect(sortQueue([q("a", 20), q("b", null), q("c", 80), q("d", 80, "2025-12-01")]).map((x) => x.request_id)).toEqual(["d", "c", "a", "b"]);
  });
  it("lists the checks nobody ran so the admin reads them", () => {
    const c = (k: string, status: "scored" | "not_checked") => ({ check_key: k, component: "consistency", status, score: null, method: "rule" });
    expect(notChecked([c("a", "scored"), c("b", "not_checked")]).map((x) => x.check_key)).toEqual(["b"]);
  });
});

import { EMPTY, looksLikePhone, problems, toBody } from "./AccessForm";
import { pickLogin, sampleAnswers, sampleNewAccount } from "../demo";
import { track } from "./RequestStatus";
import { byZone } from "./MapsPanel";

describe("access form", () => {
  const ok = { ...EMPTY, tables: ["t1", "t2"], interest: "egfr", why: "compare", purpose: "paper" };
  it("lists what is missing and nothing once complete", () => {
    expect(problems(EMPTY).length).toBe(4);
    expect(problems(ok)).toEqual([]);
    expect(problems({ ...ok, outputs: [] })).toEqual(["Pick at least one kind of output."]);
    expect(problems({ ...ok, links: "a\nb\nc\nd" })).toHaveLength(1);
  });
  it("sends the answers the server expects, with blanks as null", () => {
    const b = toBody({ ...ok, links: "x\n\n y ", supervisor: " ", collaborators: "a@x.org, b@y.org" });
    expect(b.table_ids).toEqual(["t1", "t2"]);
    expect(b.answers).toMatchObject({ research_interest: "egfr", recent_work_links: ["x", "y"], collaborator_emails: ["a@x.org", "b@y.org"], supervisor_name: null, goal_detail: null, intended_outputs: ["aggregates"] });
  });
});

describe("contact details and request track", () => {
  it("accepts a phone that looks like one and an empty one, without verifying", () => {
    expect(looksLikePhone("")).toBe(true);
    expect(looksLikePhone("+1 (555) 010-0100")).toBe(true);
    expect(looksLikePhone("call me")).toBe(false);
  });
  it("places each status on the three-step track", () => {
    expect(track("submitted")).toEqual({ at: 0, bad: false });
    expect(track("more_info_needed")).toEqual({ at: 1, bad: false });
    expect(track("declined")).toEqual({ at: 2, bad: true });
    expect(track("approved")).toEqual({ at: 2, bad: false });
  });
});

describe("demo helpers", () => {
  it("sample answers are a complete, valid request form", () => {
    const f = { ...EMPTY, ...sampleAnswers([{ table_id: "t1", name: "isolates" }, { table_id: "t2", name: "genomic_records" }], [{ topic_id: "x", name: "genomic surveillance" }]) };
    expect(problems(f)).toEqual([]);
    expect(f.tables).toEqual(["t1", "t2"]);
    expect(toBody(f).answers.domain_topic_id).toBe("x");
  });
  it("picks the saved researcher and admin logins", () => {
    const l = [{ email: "mei.tanaka@harborview-institute.example", name: "C", role: "researcher" as const, password: "p" }, { email: "elena.marquez@lakeshore-university.example", name: "A", role: "researcher" as const, password: "q" },
               { email: "marcus.hale@sluice.example", name: "S", role: "admin" as const, password: "r" }, { email: "priya.raman@sluice.example", name: "X", role: "admin" as const, password: "r" }];
    expect(pickLogin(l, "researcher")?.email).toBe("elena.marquez@lakeshore-university.example");
    expect(pickLogin(l, "admin")?.email).toBe("priya.raman@sluice.example");
    expect(pickLogin([], "admin")).toBeUndefined();
  });
  it("makes a fresh account each time, with a password long enough", () => {
    const a = sampleNewAccount(1), b = sampleNewAccount(2);
    expect(a.email).not.toBe(b.email);
    expect(a.password.length).toBeGreaterThanOrEqual(12);
  });
});

describe("maps panel", () => {
  it("shows core topics first", () => {
    const t = [{ topic_id: "1", name: "b", zone: "outside" }, { topic_id: "2", name: "a", zone: "core" }, { topic_id: "3", name: "c", zone: "adjacent" }];
    expect(byZone(t).map((x) => x.zone)).toEqual(["core", "adjacent", "outside"]);
  });
});

import { shadowNeedsReview } from "../admin/logic";
import { describe as describeProposal } from "./ProposalsPanel";

describe("map proposals and shadow results", () => {
  const p = { proposal_id: "p", map_version: 1, status: "proposed", reason: "recurring_adjacent_topic", topics: ["nephrology"], sessions: 3, email: "a@x.org", name: "Lena", created_at: "" };
  it("says in words what accepting does", () => {
    expect(describeProposal(p)).toBe("Lena returned to nephrology in 3 sessions. Accepting makes it a core topic of their live map.");
    expect(describeProposal({ ...p, reason: "needs_redeclare", topics: [] })).toContain("redeclares on the access form");
  });
  it("asks for a review only when shadow and live disagree on more than a fifth of groups", () => {
    const s = { config_version: 2, compared: 10, disagree: 2, last_run: "" };
    expect(shadowNeedsReview(s)).toBe(false);
    expect(shadowNeedsReview({ ...s, disagree: 3 })).toBe(true);
    expect(shadowNeedsReview({ ...s, compared: 0, disagree: 0 })).toBe(false);
  });
});

import { inline, parseBlocks } from "../RichText";

describe("assistant text", () => {
  it("shows bold and bullets instead of the raw markers", () => {
    expect(inline("**Isolates:** 3,000 rows")).toEqual([["Isolates:", "b"], [" 3,000 rows", ""]]);
    expect(parseBlocks("Your data includes two tables:\n- **Isolates:** 3,000 rows\n- **Genomic records:** 4,000 rows")).toEqual([
      { kind: "p", text: "Your data includes two tables:" }, { kind: "ul", items: ["**Isolates:** 3,000 rows", "**Genomic records:** 4,000 rows"] }]);
    expect(inline("a * b and ** alone")).toEqual([["a * b and ** alone", ""]]);
  });
  it("turns rows of cells into a table, with or without a separator row", () => {
    const rows = [{ kind: "table", head: ["Year", "Isolates"], rows: [["2019", "254"], ["2020", "298"]] }];
    expect(parseBlocks("Year | Isolates\n2019 | 254\n2020 | 298")).toEqual(rows);
    expect(parseBlocks("| Year | Isolates |\n|---|---|\n| 2019 | 254 |\n| 2020 | 298 |")).toEqual(rows);
    expect(parseBlocks("one | alone")).toEqual([{ kind: "p", text: "one | alone" }]);
  });
});

describe("data assistant", () => {
  it("puts a blocked question's reply in the conversation as a notice", () => {
    const e = new ApiFailure(451, { code: "blocked_by_guardrail", message: "x", detail: { code: "prompt_injection" }, request_id: "t" });
    const m = failedReply(e);
    expect(m.role).toBe("ai");
    expect(m.notice).toBe(true);
    expect(m.text).toBe("Sorry, this message can't be processed because it appears to change how the assistant works. I'm happy to help with any other question about the platform.");
  });
});
