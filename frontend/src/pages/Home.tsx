import { Link } from "react-router-dom";
import { useCallback, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Device } from "../lib/api";
import { FloorPlan, type Draft, type ViewMode } from "../components/FloorPlan";
import { ContextPanel, type HistPoint } from "../components/ContextPanel";
import { Timeline, presetRange, type Preset, type Range } from "../components/Timeline";
import { DEFAULT_LIMITS, scaleColor, type ScaleLimits } from "../lib/thermal";
import { dewPoint } from "../lib/calc";
import { useLiveRefresh } from "../lib/useOnline";
import { fmtDelta, fmtHum, fmtTemp } from "../lib/format";
import { Droplets, Thermometer, Sun, Snowflake, AlertTriangle, Layers } from "../components/Icon";

const VIEWS: Array<{ id: ViewMode; label: string }> = [
  { id: "temperature", label: "Temperatura" },
  { id: "humidity", label: "Humitat" },
  { id: "dewpoint", label: "Punt de rosada" },
  { id: "variation", label: "Variació" },
  { id: "sensors", label: "Sensors" },
];

export function Home({ online: _ignored }: { online?: boolean }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<ViewMode>("temperature");
  const [limits, setLimits] = useState<ScaleLimits>(DEFAULT_LIMITS);
  const [estimates, setEstimates] = useState(false);
  const [selection, setSelection] = useState<string | null>(null);
  const [preset, setPreset] = useState<Preset>("24h");
  const [range, setRange] = useState<Range>(() => presetRange("24h"));
  const [at, setAt] = useState<Date | null>(null);
  const [showScale, setShowScale] = useState(false);

  const live = useCallback(() => {
    qc.invalidateQueries({ queryKey: ["snapshot"] });
    qc.invalidateQueries({ queryKey: ["summary"] });
    qc.invalidateQueries({ queryKey: ["history"] });
  }, [qc]);
  useLiveRefresh(live);

  const atKey = at ? Math.floor(at.getTime() / 60000) : "live";
  const snapshot = useQuery({
    queryKey: ["snapshot", atKey],
    queryFn: () => api.snapshot(at ?? new Date()),
    refetchInterval: at ? false : 30_000,
    placeholderData: (prev) => prev,
  });
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices, staleTime: 60_000 });
  const rooms = useQuery({ queryKey: ["rooms"], queryFn: api.rooms, staleTime: 60_000 });
  const plan = useQuery({ queryKey: ["plan"], queryFn: api.plan, staleTime: 60_000 });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [placing, setPlacing] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const savePosition = async () => {
    if (!draft) return;
    setSaving(true);
    setSaveErr(null);
    try {
      await api.placeDevice(draft.deviceId, { position_x: draft.x, position_y: draft.y });
      setDraft(null);
      await Promise.all(["snapshot", "devices", "rooms", "placements"].map((k) => qc.invalidateQueries({ queryKey: [k] })));
    } catch (e) {
      setSaveErr((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const startEdit = (deviceId: string) => {
    const d = (snapshot.data?.devices ?? []).find((x) => x.device_id === deviceId);
    if (d?.position_x == null || d.position_y == null) return;
    setPlacing(null);
    setDraft({ deviceId, x: d.position_x, y: d.position_y });
    setSelection(`device:${deviceId}`);
  };
  const onPlaceAt = (deviceId: string, x: number, y: number) => {
    setPlacing(null);
    setDraft({ deviceId, x, y });
    setSelection(`device:${deviceId}`);
  };

  const selectedDevice = selection?.startsWith("device:") ? selection.slice(7) : null;
  const dayAgo = useMemo(() => new Date(Date.now() - 24 * 3600_000), [snapshot.dataUpdatedAt]); // eslint-disable-line react-hooks/exhaustive-deps
  const history = useQuery({
    queryKey: ["history", selectedDevice, Math.floor(Date.now() / 600_000)],
    enabled: !!selectedDevice,
    queryFn: () => api.history([selectedDevice!], dayAgo, new Date(), 60),
  });
  const historyMap: Record<string, HistPoint[]> = useMemo(() => {
    const out: Record<string, HistPoint[]> = {};
    for (const s of history.data?.series ?? []) out[s.device_id] = s.points;
    return out;
  }, [history.data]);

  const snap = snapshot.data;
  const interior = (snap?.devices ?? []).filter((d) => !d.is_exterior && d.temperature_c != null);
  const interiorMean = interior.length ? interior.reduce((a, d) => a + (d.temperature_c ?? 0), 0) / interior.length : null;
  const humidities = interior.map((d) => d.humidity_pct).filter((v): v is number => v != null);
  const humMean = humidities.length ? humidities.reduce((a, b) => a + b, 0) / humidities.length : null;
  const exterior = (snap?.devices ?? []).find((d) => d.is_exterior && d.temperature_c != null);
  const coldest = interior.reduce<(typeof interior)[number] | null>((a, d) => (!a || (d.temperature_c ?? 99) < (a.temperature_c ?? 99) ? d : a), null);

  const dewPoints = useMemo(() => Object.fromEntries((snap?.devices ?? []).map((d) => [d.device_id, dewPoint(d.temperature_c, d.humidity_pct)])), [snap]);
  const deviation = useMemo(() => Object.fromEntries(interior.map((d) => [d.device_id, interiorMean != null && d.temperature_c != null ? d.temperature_c - interiorMean : null])), [interior, interiorMean]);
  const roomNames = useMemo(() => Object.fromEntries((rooms.data ?? []).map((r) => [r.id, r.name])), [rooms.data]);
  const deviceMeta = useMemo(() => Object.fromEntries((devices.data ?? []).map((d) => [d.id, { name: d.name, enabled: d.enabled, sensor_type: d.sensor_type, has_humidity: d.has_humidity }])), [devices.data]);
  const isLive = at == null;
  const roomCount = rooms.data?.length ?? 0;
  const roomsWithReading = new Set(interior.map((d) => d.room_id).filter(Boolean)).size;
  const selectedMeta = selection ? (selection.startsWith("device:") ? deviceMeta[selection.slice(7)]?.name : roomNames[selection.slice(5)]) : null;

  return (
    <div className="flex flex-1 flex-col lg:grid lg:min-h-0 lg:grid-rows-[auto_minmax(0,1fr)_auto]">
      {/* Resum superior */}
      <section aria-label="Resum" className="flex shrink-0 flex-wrap items-end gap-x-10 gap-y-3 border-b border-line px-5 py-5 md:px-8">
        <Stat label="Interior" value={fmtTemp(interiorMean)} unit="°C" icon={<Thermometer className="size-[14px]" />} />
        <Stat label="Humitat" value={fmtHum(humMean)} unit="%" icon={<Droplets className="size-[14px]" />} />
        <Stat label="Exterior" value={fmtTemp(exterior?.temperature_c ?? null)} unit="°C" icon={<Sun className="size-[14px]" />} />
        <Stat label="Diferència" value={interiorMean != null && exterior?.temperature_c != null ? fmtDelta(interiorMean - exterior.temperature_c) : "—"} icon={<Snowflake className="size-[14px]" />} />
        <Stat label="Més fred" value={coldest ? `${coldest.name}` : "—"} sub={coldest ? `${fmtTemp(coldest.temperature_c)} °C` : undefined} />
        <Stat label="Sensors" value={`${(snap?.devices ?? []).filter((d) => d.is_real_reading).length}/${snap?.devices.length ?? 0}`} sub={`${roomsWithReading}/${roomCount} estances cobertes`} />
        {snapshot.isError && (
          <span className="ml-auto flex items-center gap-1.5 text-[12px] text-bad"><AlertTriangle className="size-[14px]" /> No s'han pogut carregar les dades</span>
        )}
      </section>

      <div className="grid shrink-0 grid-cols-1 lg:min-h-0 lg:grid-cols-[minmax(0,1fr)_340px]">
        {/* Plànol */}
        <section className="plan-canvas relative flex min-h-[360px] flex-col px-3 pb-3 pt-3 md:px-6">
          <div className="flex items-center gap-2 pb-2">
            <div role="tablist" aria-label="Visualització" className="no-scrollbar -mx-1 flex max-w-full items-center gap-1 overflow-x-auto rounded-full bg-paper-2 p-1">
              {VIEWS.map((v) => (
                <button key={v.id} role="tab" aria-selected={mode === v.id} type="button" onClick={() => setMode(v.id)}
                  className={`shrink-0 whitespace-nowrap rounded-full px-3 py-1 text-[12px] transition ${mode === v.id ? "bg-surface text-ink shadow-sm" : "text-ink-mute hover:text-ink"}`}>
                  {v.label}
                </button>
              ))}
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <button type="button" onClick={() => setEstimates((e) => !e)} aria-pressed={estimates}
                className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] transition ${estimates ? "border-accent text-accent" : "border-line text-ink-mute hover:text-ink"}`}>
                <Layers className="size-[13px]" /><span className="hidden sm:inline">Estimacions</span><span className="sm:hidden">Est.</span>
              </button>
              <button type="button" onClick={() => setShowScale((s) => !s)} aria-expanded={showScale}
                className="rounded-full border border-line px-3 py-1 text-[12px] text-ink-mute transition hover:text-ink">
                Escala {limits.min}–{limits.max} °C
              </button>
            </div>
          </div>

          {showScale && (
            <div className="absolute right-6 top-14 z-10 w-64 rounded-2xl border border-line bg-surface/95 p-4 shadow-lg backdrop-blur-xl">
              <p className="text-[12px] text-ink-mute">Límits de l'escala cromàtica</p>
              <div className="mt-3 grid grid-cols-2 gap-3 text-[13px]">
                <label className="flex flex-col gap-1">Mínim (°C)
                  <input type="number" step={0.5} value={limits.min} onChange={(e) => setLimits({ ...limits, min: Number(e.target.value) })} className="num rounded-md bg-paper-2 px-2 py-1" />
                </label>
                <label className="flex flex-col gap-1">Màxim (°C)
                  <input type="number" step={0.5} value={limits.max} onChange={(e) => setLimits({ ...limits, max: Number(e.target.value) })} className="num rounded-md bg-paper-2 px-2 py-1" />
                </label>
              </div>
            </div>
          )}

          <div className="relative min-h-0 flex-1">
            {plan.data?.image ? <FloorPlan key={plan.data.image} plan={plan.data} snapshot={snap} rooms={rooms.data ?? []} mode={mode} limits={limits} estimates={estimates} selected={selection}
              onSelect={setSelection} dewPoints={dewPoints} deviation={deviation}
              draft={draft} onDraft={setDraft} placing={placing} onPlaceAt={onPlaceAt} /> :
              <div className="grid min-h-[360px] place-items-center text-center">
                {plan.isPending ? <p className="text-ink-mute">Carregant el plànol…</p> :
                  plan.isError ? <p className="text-bad">No s'ha pogut carregar el plànol.</p> :
                  <div className="max-w-sm space-y-3"><p className="text-ink-soft">Encara no has configurat el plànol.</p>
                    <Link to="/configuracio" className="inline-block rounded-full bg-ink px-4 py-2 text-paper">Configura l'habitatge</Link>
                  </div>}
              </div>}
          </div>
          {(draft || placing) && (
            <div role="status" className="absolute left-1/2 top-16 z-20 flex -translate-x-1/2 items-center gap-2 rounded-full border border-line bg-surface/95 px-3 py-1.5 text-[12px] shadow-lg backdrop-blur-xl">
              {placing && !draft && <span className="text-ink-soft">Toca o fes clic al plànol per col·locar el sensor</span>}
              {draft && (
                <>
                  <span className="num text-ink-soft">x {draft.x.toFixed(4)} · y {draft.y.toFixed(4)}</span>
                  <span className="text-ink-mute">Arrossega o usa les fletxes (Maj = fi)</span>
                  <button type="button" disabled={saving} onClick={savePosition} className="rounded-full bg-ink px-3 py-1 text-paper disabled:opacity-40">Desa</button>
                  <button type="button" onClick={() => { setDraft(null); setSaveErr(null); }} className="rounded-full px-3 py-1 text-ink-soft hover:text-ink">Cancel·la</button>
                </>
              )}
              {placing && !draft && <button type="button" onClick={() => setPlacing(null)} className="rounded-full px-3 py-1 text-ink-soft hover:text-ink">Cancel·la</button>}
              {saveErr && <span className="text-bad">{saveErr}</span>}
            </div>
          )}
          {snap && interior.length === 0 && (
            <p className="mx-auto mt-3 max-w-sm text-center text-[13px] leading-relaxed text-ink-mute">
              Encara no hi ha lectures d'interior. Afegeix un dispositiu a la pantalla de dispositius per començar.
            </p>
          )}
          <Legend mode={mode} limits={limits} />
        </section>

        {/* Panell contextual */}
        <aside aria-label={selectedMeta ? `Detall: ${selectedMeta}` : "Resum de l'habitatge"}
          className="border-line px-6 py-5 lg:border-l lg:px-7">
          <ContextPanel selection={selection} snapshot={snap} rooms={rooms.data ?? []} devices={(devices.data ?? []) as Device[]}
            plan={plan.data} roomNames={roomNames} history={historyMap} dewPoints={dewPoints} interiorMean={interiorMean}
            deviceMeta={deviceMeta} isLive={isLive} onEditPosition={startEdit} onPlace={(id) => { setDraft(null); setPlacing(id); }} />
        </aside>
      </div>

      <Timeline range={range} preset={preset} onPreset={setPreset} onRange={setRange} at={at} onAt={setAt} />
    </div>
  );
}

function Stat({ label, value, unit, sub, icon }: { label: string; value: string; unit?: string; sub?: string; icon?: React.ReactNode }) {
  const empty = value === "—";
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1.5 text-[12px] text-ink-mute">{icon}{label}</p>
      <p className={`num mt-0.5 flex items-baseline gap-1 text-[20px] font-semibold tracking-[-0.02em] ${empty ? "dash-empty" : ""}`}>
        <span className="truncate">{value}</span>{unit && !empty && <span className="text-[13px] font-normal text-ink-soft">{unit}</span>}
      </p>
      {sub && <p className="num text-[12px] text-ink-mute">{sub}</p>}
    </div>
  );
}

function Legend({ mode, limits }: { mode: ViewMode; limits: ScaleLimits }) {
  if (mode === "sensors") return null;
  const lo = mode === "humidity" ? 35 : mode === "variation" ? -3 : limits.min;
  const hi = mode === "humidity" ? 75 : mode === "variation" ? 3 : limits.max;
  const unit = mode === "humidity" ? "%" : mode === "variation" ? "°C" : "°C";
  const stops = Array.from({ length: 9 }, (_, i) => scaleColor(i / 8));
  return (
    <div className="flex items-center gap-3 px-1 pt-2 text-[11px] text-ink-mute">
      <span className="num">{lo} {unit}</span>
      <div className="h-1.5 flex-1 max-w-sm rounded-full" style={{ background: `linear-gradient(90deg, ${stops.join(",")})` }} />
      <span className="num">{hi} {unit}</span>
      <span className="ml-auto hidden items-center gap-1.5 md:flex">
        <Thermometer className="size-[12px]" /> Lectura real · les zones sense sensor queden neutres
      </span>
    </div>
  );
}

export { Droplets };
