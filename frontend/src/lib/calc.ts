// Client-side mirror of backend/mesural/calc.py (Magnus). Used only for display of already-received values.
const B = 17.62;
const C = 243.12;

export function dewPoint(tempC: number | null | undefined, rh: number | null | undefined): number | null {
  if (tempC == null || rh == null || rh <= 0 || rh > 100) return null;
  const gamma = Math.log(rh / 100) + (B * tempC) / (C + tempC);
  return (C * gamma) / (B - gamma);
}
