import { describe, expect, it } from "vitest";
import { scaleColor, normalise, DEFAULT_LIMITS } from "../lib/thermal";
import { dewPoint } from "../lib/calc";
import { polygonCentroid, pointInPolygon } from "../lib/floorplan";
import { presetRange } from "../components/Timeline";

describe("thermal scale", () => {
  it("maps the limits to the cold and hot ends", () => {
    expect(scaleColor(0)).toBe("rgb(44, 92, 178)");
    expect(scaleColor(1)).toBe("rgb(214, 62, 56)");
  });
  it("clamps out-of-range values", () => {
    expect(scaleColor(-5)).toBe(scaleColor(0));
    expect(scaleColor(9)).toBe(scaleColor(1));
  });
  it("normalises temperatures against limits", () => {
    expect(normalise(19, DEFAULT_LIMITS)).toBeCloseTo(0.5, 5);
  });
});

describe("dew point (Magnus)", () => {
  it("matches the reference value at 20 °C / 50 %", () => {
    expect(dewPoint(20, 50)).toBeCloseTo(9.26, 1);
  });
  it("returns null for impossible humidity or missing values", () => {
    expect(dewPoint(20, 0)).toBeNull();
    expect(dewPoint(20, 120)).toBeNull();
    expect(dewPoint(null, 50)).toBeNull();
  });
});

describe("plan geometry", () => {
  it("computes a polygon centroid", () => {
    expect(polygonCentroid([[0, 0], [10, 0], [10, 10], [0, 10]])).toEqual([5, 5]);
  });
  it("detects containment for automatic room assignment", () => {
    const sala = [[0.1, 0.1], [0.5, 0.1], [0.5, 0.4], [0.1, 0.4]];
    expect(pointInPolygon(0.2, 0.2, sala)).toBe(true);
    expect(pointInPolygon(0.9, 0.9, sala)).toBe(false);
  });

});

describe("period presets", () => {
  it("builds a 24 h window ending now", () => {
    const now = new Date("2026-12-15T12:00:00Z");
    const r = presetRange("24h", now);
    expect(r.end.getTime()).toBe(now.getTime());
    expect(now.getTime() - r.start.getTime()).toBe(24 * 3600_000);
  });
  it("today starts at Madrid midnight (23:00 UTC previous day in winter)", () => {
    const r = presetRange("today", new Date("2026-12-15T12:00:00Z"));
    expect(r.start.toISOString()).toBe("2026-12-14T23:00:00.000Z");
  });
});
