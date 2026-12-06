import { describe, expect, it } from "vitest";
import { firstName, pretty } from "./format";

describe("firstName", () => {
  it("takes the first word, skipping a title", () => {
    expect(firstName("Priya Raman")).toBe("Priya");
    expect(firstName("Dr. Elena Marquez")).toBe("Elena");
    expect(firstName("  prof Sofia   Lindqvist ")).toBe("Sofia");
    expect(firstName("Tomás Herrera")).toBe("Tomás");
  });
  it("gives null when there is no usable name", () => {
    expect(firstName(null)).toBeNull();
    expect(firstName("")).toBeNull();
    expect(firstName("Dr.")).toBeNull();
  });
  it("still formats database names", () => {
    expect(pretty("biosafety_oversight")).toBe("Biosafety oversight");
  });
});
