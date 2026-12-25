import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Pause, Play, RotateCcw, Clock } from "./Icon";
import { fmtDateTime } from "../lib/format";

export type Range = { start: Date; end: Date };
export type Preset = "1h" | "6h" | "24h" | "today" | "yesterday" | "7d" | "30d" | "custom";

const TZ = "Europe/Madrid";

// Local wall-clock helpers in Europe/Madrid.
function madridMidnight(d: Date, offsetDays = 0): Date {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" })
    .formatToParts(d);
  const get = (t: string) => Number(parts.find((p) => p.type === t)!.value);
  const guess = Date.UTC(get("year"), get("month") - 1, get("day") + offsetDays);
  // Adjust for Madrid offset at that moment
  const offsetMin = (() => {
    const s = new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour12: false, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(guess));
    const m = s.match(/(\d{2})\/(\d{2})\/(\d{4}), (\d{2}):(\d{2})/);
    if (!m) return 60;
    const asUtc = Date.UTC(+m[3]!, +m[1]! - 1, +m[2]!, +m[4]!, +m[5]!);
    return Math.round((asUtc - guess) / 60000);
  })();
  return new Date(guess - offsetMin * 60000);
}

export function presetRange(p: Exclude<Preset, "custom">, now = new Date()): Range {
  const H = 3600_000;
  switch (p) {
    case "1h": return { start: new Date(now.getTime() - H), end: now };
    case "6h": return { start: new Date(now.getTime() - 6 * H), end: now };
    case "24h": return { start: new Date(now.getTime() - 24 * H), end: now };
    case "today": return { start: madridMidnight(now), end: now };
    case "yesterday": return { start: madridMidnight(now, -1), end: madridMidnight(now) };
    case "7d": return { start: new Date(now.getTime() - 7 * 24 * H), end: now };
    case "30d": return { start: new Date(now.getTime() - 30 * 24 * H), end: now };
  }
}

const SPEEDS = [1, 10, 60, 300] as const;

type Props = {
  range: Range;
  preset: Preset;
  onPreset: (p: Preset) => void;
  onRange: (r: Range) => void;
  at: Date | null; // null = real time
  onAt: (d: Date | null) => void;
};

export function Timeline({ range, preset, onPreset, onRange, at, onAt }: Props) {
  const total = Math.max(1, range.end.getTime() - range.start.getTime());
  const current = at ? at.getTime() : range.end.getTime();
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(60);
  const raf = useRef<number | null>(null);
  const last = useRef<number>(0);

  // Playback: advances the cursor by (speed × real elapsed ms) and respects the selected range.
  useEffect(() => {
    if (!playing) return;
    const tick = (now: number) => {
      const dt = last.current ? now - last.current : 0;
      last.current = now;
      const next = (at ? at.getTime() : range.start.getTime()) + dt * speed;
      if (next >= range.end.getTime()) {
        onAt(range.end);
        setPlaying(false);
        return;
      }
      onAt(new Date(next));
      raf.current = requestAnimationFrame(tick);
    };
    last.current = 0;
    raf.current = requestAnimationFrame(tick);
    return () => { if (raf.current) cancelAnimationFrame(raf.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, speed]);

  const pct = ((current - range.start.getTime()) / total) * 100;
  const isLive = at == null;

  return (
    <section aria-label="Reproducció temporal" className="shrink-0 border-t border-line bg-surface/60 px-5 py-3 backdrop-blur-xl md:px-8">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <div className="no-scrollbar -mx-1 flex max-w-full items-center gap-1 overflow-x-auto px-1" role="group" aria-label="Períodes">
          {(["1h", "6h", "24h", "today", "yesterday", "7d", "30d"] as const).map((p) => (
            <button key={p} type="button" onClick={() => { onPreset(p); onRange(presetRange(p)); onAt(null); setPlaying(false); }}
              className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-[12px] transition ${preset === p ? "bg-ink text-paper" : "text-ink-mute hover:text-ink"}`}>
              {{ "1h": "1 h", "6h": "6 h", "24h": "24 h", today: "Avui", yesterday: "Ahir", "7d": "7 dies", "30d": "30 dies" }[p]}
            </button>
          ))}
          <label className="ml-1 hidden items-center gap-1.5 text-[12px] text-ink-mute md:flex">
            <Clock className="size-[13px]" />
            <span className="sr-only">Rang personalitzat</span>
            <input type="datetime-local" aria-label="Inici del rang" className="rounded-md bg-paper-2 px-1.5 py-0.5 text-ink num"
              value={toLocalInput(range.start)} onChange={(e) => { onPreset("custom"); onRange({ ...range, start: fromLocalInput(e.target.value) }); onAt(null); }} />
            <span>→</span>
            <input type="datetime-local" aria-label="Fi del rang" className="rounded-md bg-paper-2 px-1.5 py-0.5 text-ink num"
              value={toLocalInput(range.end)} onChange={(e) => { onPreset("custom"); onRange({ ...range, end: fromLocalInput(e.target.value) }); onAt(null); }} />
          </label>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
        <button type="button" aria-label={playing ? "Pausa" : "Reprodueix"} onClick={() => {
            if (!playing && at == null) onAt(range.start);
            setPlaying((p) => !p);
          }}
          className="grid size-9 shrink-0 place-items-center rounded-full bg-ink text-paper transition hover:scale-[1.04] active:scale-95">
          {playing ? <Pause className="size-4" /> : <Play className="size-4 translate-x-[1px]" />}
        </button>
        <div className="relative order-last w-full flex-1 md:order-none md:w-auto">
          <input type="range" min={range.start.getTime()} max={range.end.getTime()} step={60_000}
            value={current} aria-label="Moment visualitzat" aria-valuetext={fmtDateTime(new Date(current).toISOString())}
            onChange={(e) => { setPlaying(false); onAt(new Date(Number(e.target.value))); }}
            className="timeline-slider w-full" style={{ "--pct": `${pct}%` } as CSSProperties} />
        </div>
        <div className="flex shrink-0 items-center gap-1" role="group" aria-label="Velocitat">
          {SPEEDS.map((s) => (
            <button key={s} type="button" onClick={() => setSpeed(s)}
              className={`num rounded-full px-2 py-0.5 text-[11px] ${speed === s ? "bg-paper-2 text-ink" : "text-ink-mute hover:text-ink"}`}>
              {s}×
            </button>
          ))}
        </div>
        <button type="button" onClick={() => { setPlaying(false); onAt(null); }} disabled={isLive}
          className="flex shrink-0 items-center gap-1.5 rounded-full border border-line px-3 py-1 text-[12px] text-ink-soft transition hover:text-ink disabled:opacity-40">
          <RotateCcw className="size-[13px]" /> Temps real
        </button>
      </div>
      <div className="num mt-1.5 flex justify-between text-[11px] text-ink-mute">
        <span>{fmtDateTime(range.start.toISOString())}</span>
        <span className={isLive ? "text-good" : "text-ink"}>{isLive ? "En directe" : fmtDateTime(new Date(current).toISOString())}</span>
        <span>{fmtDateTime(range.end.toISOString())}</span>
      </div>
    </section>
  );
}

function toLocalInput(d: Date): string {
  const parts = new Intl.DateTimeFormat("sv-SE", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
  return parts.replace(" ", "T");
}

function fromLocalInput(v: string): Date {
  // Interprets the input as Europe/Madrid wall-clock time.
  const [date, time] = v.split("T");
  const [y, mo, da] = (date ?? "1970-01-01").split("-").map(Number) as [number, number, number];
  const [h, mi] = (time ?? "00:00").split(":").map(Number) as [number, number];
  const guess = Date.UTC(y, mo - 1, da, h, mi);
  const probe = new Date(guess);
  const shown = new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour12: false, hour: "2-digit", minute: "2-digit" }).format(probe);
  const [sh, sm] = shown.split(":").map(Number) as [number, number];
  const diffMin = (h * 60 + mi) - (sh * 60 + sm);
  return new Date(guess + diffMin * 60000);
}

export const useRangeLabel = (r: Range) => useMemo(() => `${fmtDateTime(r.start.toISOString())} – ${fmtDateTime(r.end.toISOString())}`, [r]);
