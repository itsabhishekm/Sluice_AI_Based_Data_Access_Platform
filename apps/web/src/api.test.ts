import { describe, expect, it } from "vitest";
import { ApiFailure, explain } from "./api";

const err = (code: string, detail: Record<string, unknown> = {}) => new ApiFailure(451, { code, message: "raw", detail, request_id: "t" });

describe("explain", () => {
  it("prefers the guardrail code over the generic one", () => {
    expect(explain(err("blocked_by_guardrail", { code: "row_request" }))).toMatch(/not see data rows/);
    expect(explain(err("blocked_by_guardrail", { code: "prompt_injection" }))).toMatch(/change how the assistant/);
  });
  it("uses the error code, then the raw message, then a safe default", () => {
    expect(explain(err("no_grant"))).toMatch(/Request access/);
    expect(explain(err("something_new"))).toBe("raw");
    expect(explain(new Error("x"))).toMatch(/Something went wrong/);
  });
});
