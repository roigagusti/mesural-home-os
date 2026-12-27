import { describe, expect, it } from "vitest";
import { slugify } from "./Provisioning";

describe("slugify", () => {
  it("proposes a device identifier from a Catalan name", () => {
    expect(slugify("Estudi de la Clara")).toBe("estudi-de-la-clara");
    expect(slugify("Mesural C · balcó")).toBe("mesural-c-balco");
  });
  it("refuses names that cannot form a valid identifier", () => {
    expect(slugify("")).toBe("");
    expect(slugify("!!")).toBe("");
  });
});
