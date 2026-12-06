import { describe, expect, it } from "vitest";
import { ACTION_PICK, Report, componentPoints, diffVersions, drivers, headline, isConfirm, slaText, suggestedVerdict, ago, bandOf, chipFor } from "./logic";
import { parse } from "./route";

const check = (key: string, component: string, score: number | null, text = "") => ({ check_key: key, component, status: score === null ? ("not_checked" as const) : ("scored" as const), score, method: "rule", evidence: text ? [{ kind: "quote", text }] : [] });
const report = (over: Partial<NonNullable<Report["report"]>> = {}): NonNullable<Report["report"]> => ({
  risk_index: 50, band: "medium", confidence: "high", floor_applied: null, suggested_action: "approve_staged", generated_at: null, weights: null, band_cuts: null,
  components: { consistency: 0.5, verification: 0.5, exposure: 0.5, specificity: 0.5 }, missing_items: [], checks: [], ...over,
});

describe("how the index adds up", () => {
  it("splits 100 points between the four parts and they add up to the index", () => {
    const r = report({ components: { consistency: 0.2, verification: 0.4, exposure: 0.8, specificity: 0.5 } });
    const p = componentPoints(r);
    expect(Math.round(p.consistency)).toBe(20); expect(Math.round(p.verification)).toBe(18); expect(Math.round(p.exposure)).toBe(20); expect(Math.round(p.specificity)).toBe(10);
    expect(Math.round(Object.values(p).reduce((a, b) => a + b, 0))).toBe(68);
  });
  it("treats exposure as concern and the other three as comfort", () => {
    const calm = componentPoints(report({ components: { consistency: 1, verification: 1, exposure: 0, specificity: 1 } }));
    expect(Object.values(calm).every((x) => x === 0)).toBe(true);
  });
  it("uses the weights that came with the report", () => {
    const p = componentPoints(report({ weights: { consistency: 1, verification: 0, exposure: 0, specificity: 0 }, components: { consistency: 0, verification: 0, exposure: 0, specificity: 0 } }));
    expect(p.consistency).toBe(100);
  });
});

describe("drivers", () => {
  it("names the checks that moved the index most and skips ones nobody ran", () => {
    const r = report({ checks: [check("duplication", "specificity", 0.9), check("text_specificity", "specificity", 0.1, "Vague answers."), check("authorship_links", "verification", null), check("identity_affiliation", "verification", 0.0, "Personal email address.")] });
    const d = drivers(r);
    expect(d.map((x) => x.key)).toEqual(["identity_affiliation", "text_specificity"]);
    expect(d[0].text).toBe("Personal email address.");
  });
});

describe("headline and advice", () => {
  it("is plain for a low request and names the first gap for a high one", () => {
    expect(headline("Ann", report({ band: "low" }))).toContain("consistent");
    const high = report({ band: "high", checks: [check("identity_affiliation", "verification", 0, "Personal email.")] });
    expect(headline("Bob", high)).toContain("identity and affiliation");
    expect(headline("Cy", null)).toContain("not been analysed");
  });
  it("maps the server's suggestion to a button, and never to a decision", () => {
    expect(ACTION_PICK.approve_standard).toBe("approve"); expect(ACTION_PICK.hold_or_reduce).toBe("info"); expect(ACTION_PICK.decline_with_reason).toBe("decline");
  });
});

describe("clock and labels", () => {
  const now = new Date("2026-01-10T12:00:00Z").getTime();
  it("counts hours left and marks late requests", () => {
    expect(slaText("2026-01-10T20:00:00Z", now)).toEqual({ text: "8 h left", late: false, soon: false });
    expect(slaText("2026-01-10T15:00:00Z", now).soon).toBe(true);
    expect(slaText("2026-01-10T09:00:00Z", now)).toEqual({ text: "Overdue 3 h", late: true, soon: true });
    expect(ago("2026-01-10T10:00:00Z", now)).toBe("2 h ago"); expect(ago("2026-01-07T12:00:00Z", now)).toBe("3 d ago");
  });
  it("reads band and level in either case", () => {
    expect([bandOf("High"), bandOf("medium"), bandOf("mild"), bandOf(null)]).toEqual(["hi", "md", "lo", "lo"]);
    expect([chipFor("HIGH"), chipFor("low"), chipFor("mild")]).toEqual(["crit", "good", "info"]);
  });
});

describe("flags", () => {
  it("leans towards a quiet outcome for a mild drift flag and a re-declaration for a bigger one", () => {
    expect(suggestedVerdict("drift", "mild")).toBe("benign"); expect(suggestedVerdict("drift", "high")).toBe("needs_redeclare");
    expect(suggestedVerdict("collusion", "medium")).toBe("needs_declaration"); expect(suggestedVerdict("collusion", "high")).toBe("suspected_collusion");
  });
  it("offers a follow-up only for a confirmed finding", () => {
    expect(isConfirm("confirmed_drift")).toBe(true); expect(isConfirm("confirmed_collusion")).toBe(true); expect(isConfirm("benign")).toBe(false);
  });
});

describe("view versions", () => {
  const c = (name: string, tier = 1) => ({ table: "t", name, tier });
  const v = (version: number, cols: ReturnType<typeof c>[], row_limit = 100) => ({ version, row_limit, reason: null, saved_at: "2026-01-01T00:00:00Z", columns: cols });
  it("reports what each version added, dropped and whether it widened the view", () => {
    const v1 = v(1, [c("a"), c("b")]), v2 = v(2, [c("a"), c("b"), c("ssn", 3)]), v3 = v(3, [c("a")], 50);
    expect(diffVersions(undefined, v1)).toMatchObject({ wider: false });
    const d = diffVersions(v1, v2); expect(d.add.map((x) => x.name)).toEqual(["ssn"]); expect(d.sensAdd).toBe(1); expect(d.wider).toBe(true);
    const e = diffVersions(v2, v3); expect(e.del.map((x) => x.name)).toEqual(["b", "ssn"]); expect(e.wider).toBe(false);
  });
  it("counts a bigger row limit as widening even with the same columns", () => {
    expect(diffVersions(v(1, [c("a")], 10), v(2, [c("a")], 99)).wider).toBe(true);
  });
});

describe("address", () => {
  it("reads a screen and an id out of the hash, ids may contain dashes", () => {
    expect(parse("")).toEqual({ name: "requests", id: "" });
    expect(parse("#drift")).toEqual({ name: "drift", id: "" });
    expect(parse("#req-1b2c-3d4e")).toEqual({ name: "req", id: "1b2c-3d4e" });
  });
});
