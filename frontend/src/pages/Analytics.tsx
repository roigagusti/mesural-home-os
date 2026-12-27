import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, exportUrl } from "../lib/api";
import { presetRange, type Preset, type Range } from "../components/Timeline";
import { fmtTemp, fmtTime } from "../lib/format";
import { Download, Check } from "../components/Icon";

const PALETTE = ["#1a7cf5", "#14b8c9", "#1f9d6b", "#d98a1c", "#d6453d", "#8a5cf6"];
const PRESETS: Preset[] = ["1h", "6h", "24h", "today", "7d", "30d"];
const PRESET_LABEL: Record<string, string> = { "1h": "1 h", "6h": "6 h", "24h": "24 h", today: "Avui", "7d": "7 dies", "30d": "30 dies" };

/** Nice axis ticks (1, 2, 2.5 or 5 × 10^k) between lo and hi. */
function niceTicks(lo: number, hi: number, count = 4): number[] {
  const raw = (hi - lo) / count || 1;
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((st) => st >= raw) ?? raw;
  const start = Math.ceil(lo / step) * step;
  const out: number[] = [];
  for (let v = start; v <= hi + 1e-9; v += step) out.push(Number(v.toFixed(6)));
  return out;
}

export function Analytics() {
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices, staleTime: 60_000 });
  const [picked, setPicked] = useState<string[]>(() => {
    const q = new URLSearchParams(window.location.search).get("devices");
    return q ? q.split(",") : [];
  });
  const [range, setRange] = useState<Range>(() => presetRange("24h"));
  const [preset, setPreset] = useState<Preset>("24h");
  const [bucket, setBucket] = useState(15);
  const [hover, setHover] = useState<number | null>(null);
  const [tempLow, setTempLow] = useState(18);
  const [humHigh, setHumHigh] = useState(65);
  const [lossWindow, setLossWindow] = useState(60);

  const active = picked.length ? picked : (devices.data ?? []).filter((d) => d.enabled && !d.is_exterior).slice(0, 3).map((d) => d.id);
  const names = Object.fromEntries((devices.data ?? []).map((d) => [d.id, d.name]));

  const series = useQuery({
    queryKey: ["analytics", active.join(","), range.start.getTime(), range.end.getTime(), bucket],
    enabled: active.length > 0,
    queryFn: () => api.history(active, range.start, range.end, bucket),
  });
  const summary = useQuery({
    queryKey: ["analytics-summary", active.join(","), range.start.getTime(), range.end.getTime(), tempLow, humHigh, lossWindow],
    enabled: active.length > 0,
    queryFn: () => api.analyticsSummary(active, range.start, range.end, tempLow, humHigh, lossWindow),
  });
  const cooling = useQuery({
    queryKey: ["cooling", active[0], range.start.getTime(), range.end.getTime()],
    enabled: !!active[0],
    queryFn: () => api.cooling(active[0]!, range.start, range.end),
  });

  const lines = (series.data?.series ?? []).map((s, i) => ({ id: s.device_id, color: PALETTE[i % PALETTE.length]!, points: s.points, coverage: s.coverage_pct, samples: s.samples }));
  const { lo, hi, times } = useMemo(() => {
    const all = lines.flatMap((l) => l.points);
    const ts = Array.from(new Set(all.map((p) => p.at))).sort();
    return { lo: all.length ? Math.min(...all.map((p) => p.min)) : 15, hi: all.length ? Math.max(...all.map((p) => p.max)) : 25, times: ts };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series.data]);
  const yMin = Math.floor(lo - 0.5), yMax = Math.ceil(hi + 0.5);
  const yTicks = niceTicks(yMin, yMax, 4);

  const W = 960, H = 340, PL = 48, PR = 16, PT = 16, PB = 36;
  const xOf = (i: number) => PL + (times.length <= 1 ? 0 : (i / (times.length - 1)) * (W - PL - PR));
  const yOf = (v: number) => PT + (H - PT - PB) - ((v - yMin) / (yMax - yMin || 1)) * (H - PT - PB);
  const xTickIdx = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(f * Math.max(0, times.length - 1)));

  const togglePick = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(0, 6)));
  const sumByDevice = Object.fromEntries((summary.data?.devices ?? []).map((d) => [d.device_id, d]));

  // Room comparison: mean over the range per selected sensor, ranked coldest first.
  const ranking = lines
    .map((l) => ({ id: l.id, name: names[l.id] ?? l.id, color: l.color, mean: l.points.length ? l.points.reduce((a, p) => a + p.avg, 0) / l.points.length : null,
      min: l.points.length ? Math.min(...l.points.map((p) => p.min)) : null, max: l.points.length ? Math.max(...l.points.map((p) => p.max)) : null }))
    .filter((r) => r.mean != null)
    .sort((a, b) => (a.mean ?? 0) - (b.mean ?? 0));

  return (
    <div className="mx-auto grid max-w-[1200px] gap-10 px-5 py-10 md:px-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">Anàlisi</p>
          <h1 className="mt-1 text-[28px] font-semibold tracking-[-0.025em]">Històric tèrmic</h1>
        </div>
        <a href={exportUrl(active, range.start, range.end)} download
          className="flex items-center gap-2 rounded-full border border-line px-4 py-2 text-[13px] text-ink-soft transition hover:text-ink">
          <Download className="size-[14px]" /> Exporta CSV
        </a>
      </header>

      <div className="grid gap-4">
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Període">
          {PRESETS.map((p) => (
            <button key={p} type="button" onClick={() => { setPreset(p); setRange(presetRange(p as Exclude<Preset, "custom">)); }}
              className={`rounded-full px-3 py-1 text-[12px] transition ${preset === p ? "bg-ink text-paper" : "text-ink-mute hover:text-ink"}`}>{PRESET_LABEL[p]}</button>
          ))}
          <span className="mx-3 h-4 w-px bg-line" aria-hidden />
          <label className="flex items-center gap-2 text-[12px] text-ink-mute">Agregació
            <select value={bucket} onChange={(e) => setBucket(Number(e.target.value))} className="rounded-md bg-paper-2 px-2 py-1 text-ink">
              {[1, 5, 15, 60, 360].map((b) => <option key={b} value={b}>{b} min</option>)}
            </select>
          </label>
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Sensors">
          {(devices.data ?? []).map((d) => {
            const on = active.includes(d.id);
            return (
              <button key={d.id} type="button" onClick={() => togglePick(d.id)} aria-pressed={on}
                className={`flex items-center gap-2 rounded-full border px-3 py-1 text-[12px] transition ${on ? "border-line bg-surface text-ink" : "border-transparent text-ink-mute hover:text-ink"}`}>
                {on && <Check className="size-[12px] text-accent" />} {d.name}
              </button>
            );
          })}
        </div>
      </div>

      <figure className="rounded-3xl bg-surface px-5 pb-4 pt-6 md:px-8">
        <div className="mb-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-[12px] text-ink-soft">
          {lines.map((l) => (
            <span key={l.id} className="flex items-center gap-2"><span className="inline-block h-[2px] w-4 rounded-full" style={{ background: l.color }} />{names[l.id]}</span>
          ))}
          <span className="ml-auto flex items-center gap-2 text-ink-mute"><span className="inline-block h-px w-4 border-t border-dashed border-bad" />Llindar {tempLow} °C</span>
        </div>
        {series.isPending && active.length > 0 && <p className="py-24 text-center text-[13px] text-ink-mute">Carregant lectures…</p>}
        {!series.isPending && times.length === 0 && (
          <p className="py-24 text-center text-[13px] text-ink-mute">Sense lectures en aquest període. No es mostren valors estimats.</p>
        )}
        {times.length > 0 && (
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full select-none" role="img" aria-label="Gràfic de temperatures"
            onMouseLeave={() => setHover(null)}
            onMouseMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const x = ((e.clientX - rect.left) / rect.width) * W;
              const i = Math.round(((x - PL) / (W - PL - PR)) * (times.length - 1));
              setHover(Math.min(times.length - 1, Math.max(0, i)));
            }}>
            {yTicks.map((v) => (
              <g key={v}>
                <line x1={PL} x2={W - PR} y1={yOf(v)} y2={yOf(v)} stroke="var(--color-line)" />
                <text x={PL - 10} y={yOf(v) + 4} textAnchor="end" className="num" fontSize="11" fill="var(--color-ink-mute)">{v}</text>
              </g>
            ))}
            {xTickIdx.map((i, k) => (
              <text key={k} x={xOf(i)} y={H - 10} textAnchor={k === 0 ? "start" : k === 4 ? "end" : "middle"} className="num" fontSize="11" fill="var(--color-ink-mute)">
                {fmtTime(times[i])}
              </text>
            ))}
            <line x1={PL} x2={W - PR} y1={yOf(tempLow)} y2={yOf(tempLow)} stroke="var(--color-bad)" strokeDasharray="4 4" opacity={0.6} />
            {lines.map((l) => {
              const byTime = new Map(l.points.map((p) => [p.at, p]));
              // Gaps are broken, never bridged.
              let d = "", pen = false;
              times.forEach((t, i) => {
                const p = byTime.get(t);
                if (!p) { pen = false; return; }
                d += `${pen ? "L" : "M"}${xOf(i).toFixed(1)},${yOf(p.avg).toFixed(1)} `;
                pen = true;
              });
              return <path key={l.id} d={d} fill="none" stroke={l.color} strokeWidth={1.8} strokeLinejoin="round" strokeLinecap="round" />;
            })}
            {hover != null && <line x1={xOf(hover)} x2={xOf(hover)} y1={PT} y2={H - PB} stroke="var(--color-ink-mute)" strokeDasharray="2 3" />}
          </svg>
        )}
        <figcaption className="num mt-2 min-h-[20px] text-[12px] text-ink-soft" aria-live="polite">
          {hover != null && times[hover] && (
            <span className="flex flex-wrap gap-x-5 gap-y-1">
              <span className="text-ink">{fmtTime(times[hover])}</span>
              {lines.map((l) => {
                const p = l.points.find((q) => q.at === times[hover]);
                return <span key={l.id} style={{ color: l.color }}>{names[l.id]} {p ? `${fmtTemp(p.avg)} °C (${fmtTemp(p.min)}–${fmtTemp(p.max)})` : "sense dades"}</span>;
              })}
            </span>
          )}
        </figcaption>
      </figure>

      <section aria-label="Llindars" className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="grid gap-4 rounded-3xl bg-surface p-6">
          <h2 className="text-[15px] font-semibold">Llindars i criteris</h2>
          <div className="grid grid-cols-3 gap-3 text-[12px] text-ink-mute">
            <label className="grid gap-1">Temperatura per sota de (°C)
              <input type="number" step={0.5} value={tempLow} onChange={(e) => setTempLow(Number(e.target.value))} className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
            <label className="grid gap-1">Humitat per sobre de (%)
              <input type="number" step={1} value={humHigh} onChange={(e) => setHumHigh(Number(e.target.value))} className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
            <label className="grid gap-1">Finestra de pèrdua (min)
              <input type="number" step={5} min={5} value={lossWindow} onChange={(e) => setLossWindow(Number(e.target.value))} className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
          </div>
          <div className="grid gap-3 pt-2">
            {(active).map((id) => {
              const s = sumByDevice[id];
              if (!s) return null;
              return (
                <div key={id} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 border-t border-line pt-3 text-[13px]">
                  <span className="text-ink-soft">{names[id] ?? id}</span>
                  <span className="num text-right text-ink-mute">{s.samples} mostres</span>
                  <dl className="num col-span-2 mt-1 grid grid-cols-3 gap-2">
                    <div><dt className="text-[11px] text-ink-mute">Per sota del llindar</dt><dd>{formatMinutes(s.minutes_below_temp)}</dd></div>
                    <div><dt className="text-[11px] text-ink-mute">Humitat alta</dt><dd>{formatMinutes(s.minutes_above_humidity)}</dd></div>
                    <div><dt className="text-[11px] text-ink-mute">Sense dades</dt><dd>{formatMinutes(s.minutes_missing_data)}</dd></div>
                    <div className="col-span-3"><dt className="text-[11px] text-ink-mute">Major pèrdua en {lossWindow} min</dt>
                      <dd>{s.largest_loss_in_window ? `${fmtTemp(s.largest_loss_in_window.loss_c)} °C a partir de les ${fmtTime(s.largest_loss_in_window.starts_at)}` : "—"}</dd></div>
                  </dl>
                </div>
              );
            })}
          </div>
        </div>

        <div className="grid gap-4 rounded-3xl bg-surface p-6">
          <h2 className="text-[15px] font-semibold">Comparació d'estances</h2>
          {ranking.length === 0 && <p className="text-[13px] text-ink-mute">Sense lectures per comparar.</p>}
          <ol className="flex flex-col gap-3">
            {ranking.map((r, i) => {
              const span = (ranking[ranking.length - 1]!.mean ?? 0) - (ranking[0]!.mean ?? 0) || 1;
              const pct = (((r.mean ?? 0) - (ranking[0]!.mean ?? 0)) / span) * 100;
              return (
                <li key={r.id} className="flex items-center gap-3 text-[13px]">
                  <span className="num text-ink-mute">{i + 1}</span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center justify-between gap-2"><span className="truncate">{r.name}</span>
                      <span className="num text-ink-soft">{fmtTemp(r.mean)} °C</span></span>
                    <span className="mt-1.5 block h-[3px] overflow-hidden rounded-full bg-paper-2">
                      <span className="block h-full rounded-full transition-[width] duration-700" style={{ width: `${Math.max(6, pct)}%`, background: r.color }} />
                    </span>
                  </span>
                  <span className="num w-[90px] text-right text-[12px] text-ink-mute">{fmtTemp(r.min)}–{fmtTemp(r.max)}</span>
                </li>
              );
            })}
          </ol>
        </div>
      </section>

      <section className="grid gap-6 md:grid-cols-2">
        {active.slice(0, 1).map((id) => (
          <div key={id} className="rounded-3xl bg-surface p-6">
            <h2 className="text-[15px] font-semibold">Refredament · {names[id] ?? id}</h2>
            {cooling.data?.insufficient_data ? (
              <p className="mt-4 text-[13px] text-ink-mute">Dades insuficients per calcular la velocitat de refredament.</p>
            ) : (
              <dl className="num mt-4 grid grid-cols-2 gap-x-6 gap-y-3 text-[13px]">
                <dt className="text-ink-mute">Velocitat (°C/h)</dt><dd>{String(cooling.data?.cooling_rate_c_per_h ?? "—")}</dd>
                <dt className="text-ink-mute">Temps per perdre 1 °C</dt><dd>{cooling.data?.time_to_drop_1c_min == null ? "—" : `${cooling.data.time_to_drop_1c_min} min`}</dd>
                <dt className="text-ink-mute">Temps per perdre 2 °C</dt><dd>{cooling.data?.time_to_drop_2c_min == null ? "—" : `${cooling.data.time_to_drop_2c_min} min`}</dd>
              </dl>
            )}
          </div>
        ))}
        <div className="rounded-3xl bg-surface p-6">
          <h2 className="text-[15px] font-semibold">Mínimes i màximes diàries</h2>
          <div className="mt-4 max-h-[260px] overflow-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="text-[11px] uppercase tracking-[0.08em] text-ink-mute">
                <tr><th className="pb-2 font-medium">Dia</th><th className="pb-2 font-medium">Mínima</th><th className="pb-2 font-medium">Màxima</th></tr>
              </thead>
              <tbody className="num">
                {(summary.data?.devices ?? []).flatMap((d) => d.daily.map((day) => ({ ...day, id: d.device_id })))
                  .map((day) => (
                    <tr key={`${day.id}-${day.day}`} className="border-t border-line">
                      <td className="py-2 text-ink-soft">{names[day.id] ?? day.id} · {day.day.slice(5)}</td>
                      <td className="py-2">{fmtTemp(day.min_c)} °C <span className="text-ink-mute">{fmtTime(day.min_at)}</span></td>
                      <td className="py-2">{fmtTemp(day.max_c)} °C <span className="text-ink-mute">{fmtTime(day.max_at)}</span></td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <p className="text-[12px] leading-relaxed text-ink-mute">
        Fórmules i criteris: docs/thermal-calculations.md. Els buits superiors a tres vegades l'interval esperat es mostren com a dades absents i no compten com a temps per sota del llindar.
      </p>
    </div>
  );
}

function formatMinutes(m: number): string {
  if (m < 60) return `${Math.round(m)} min`;
  const h = Math.floor(m / 60), r = Math.round(m % 60);
  return r ? `${h} h ${r} min` : `${h} h`;
}
