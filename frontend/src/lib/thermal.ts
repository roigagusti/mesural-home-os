// Continuous, perceptually-ordered scale: blue -> turquoise -> green -> yellow -> orange -> red.
export const STOPS: Array<[number, [number, number, number]]> = [
  [0, [44, 92, 178]],
  [0.2, [70, 168, 214]],
  [0.4, [46, 196, 190]],
  [0.55, [120, 200, 128]],
  [0.7, [240, 200, 86]],
  [0.85, [240, 142, 62]],
  [1, [214, 62, 56]],
];

export function scaleColor(t: number): string {
  const x = Math.min(1, Math.max(0, t));
  for (let i = 1; i < STOPS.length; i++) {
    const [t1, c1] = STOPS[i]!;
    const [t0, c0] = STOPS[i - 1]!;
    if (x <= t1) {
      const k = (x - t0) / (t1 - t0);
      const c = c0.map((v, j) => Math.round(v + (c1[j]! - v) * k));
      return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
    }
  }
  return "rgb(214, 62, 56)";
}

export type ScaleLimits = { min: number; max: number };
export const DEFAULT_LIMITS: ScaleLimits = { min: 14, max: 24 };

export const normalise = (v: number, lim: ScaleLimits) => (v - lim.min) / (lim.max - lim.min);
