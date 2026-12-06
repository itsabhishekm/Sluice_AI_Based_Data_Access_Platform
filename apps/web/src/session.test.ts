import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isExpired, restore, save, signIn, signUpProblem } from "./session";

const store = new Map<string, string>();
beforeEach(() => {
  store.clear();
  vi.stubGlobal("sessionStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) });
});
afterEach(() => vi.unstubAllGlobals());

describe("session", () => {
  it("signs in and records when the token runs out", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ access_token: "t", role: "admin", user_id: "u", expires_in: 60 }) })));
    const s = await signIn("a@x.org", "pw", 1000);
    expect(s).toEqual({ token: "t", role: "admin", userId: "u", expiresAt: 61000 });
    const call = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(call[0]).toBe("/v1/auth/login");
    expect(JSON.parse(call[1].body)).toEqual({ email: "a@x.org", password: "pw" });
  });
  it("keeps a live session across a refresh and drops an expired or damaged one", () => {
    save({ token: "t", role: "researcher", userId: "u", expiresAt: 100_000 });
    expect(restore(10_000)?.token).toBe("t");
    expect(restore(99_000)).toBeNull();                          // inside the last 5 seconds
    store.set("sluice.session", "{not json"); expect(restore(0)).toBeNull();
    store.set("sluice.session", JSON.stringify({ token: "t", role: "root", expiresAt: 9e9 })); expect(restore(0)).toBeNull();
    save(null); expect(store.size).toBe(0);
  });
  it("treats the last seconds as expired", () => {
    expect(isExpired({ token: "t", role: "admin", userId: "u", expiresAt: 10_000 }, 5_001)).toBe(true);
    expect(isExpired({ token: "t", role: "admin", userId: "u", expiresAt: 10_000 }, 4_000)).toBe(false);
  });
});

describe("sign-up checks", () => {
  it("names the first thing wrong, and nothing when the details are fine", () => {
    expect(signUpProblem("nope", "a-long-enough-pass", "a-long-enough-pass")).toMatch(/valid email/);
    expect(signUpProblem("a@b.org", "short", "short")).toMatch(/at least 12/);
    expect(signUpProblem("a@b.org", "a-long-enough-pass", "a-long-enough-pasX")).toMatch(/do not match/);
    expect(signUpProblem("a@b.org", "a-long-enough-pass", "a-long-enough-pass")).toBe("");
  });
});
