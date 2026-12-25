const TZ = "Europe/Madrid";

export const fmtTemp = (v: number | null | undefined) =>
  v == null ? "—" : v.toLocaleString("ca-ES", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const fmtHum = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v).toLocaleString("ca-ES")}`;

export const fmtTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString("ca-ES", { hour: "2-digit", minute: "2-digit", timeZone: TZ }) : "—";

export const fmtDateTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("ca-ES", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: TZ }) : "—";

export const fmtDay = (d: Date) => d.toLocaleDateString("ca-ES", { weekday: "short", day: "2-digit", month: "2-digit", timeZone: TZ });

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "mai";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return `fa ${s} s`;
  if (s < 3600) return `fa ${Math.round(s / 60)} min`;
  if (s < 86400) return `fa ${Math.round(s / 3600)} h`;
  return `fa ${Math.round(s / 86400)} d`;
}

export const fmtDelta = (v: number | null | undefined) =>
  v == null ? "—" : `${v > 0 ? "+" : ""}${v.toLocaleString("ca-ES", { maximumFractionDigits: 1 })} °C`;

// Highest MAJOR.MINOR.PATCH version of a list (numeric, not alphabetical: "2.0.10" > "2.0.9").
export function latestVersion<T extends { version: string }>(items: T[]): T | undefined {
  const key = (v: string) => v.split(".").map((n) => Number(n) || 0);
  return [...items].sort((a, b) => {
    const x = key(a.version), y = key(b.version);
    for (let i = 0; i < 3; i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) - (y[i] ?? 0);
    return 0;
  }).at(-1);
}
