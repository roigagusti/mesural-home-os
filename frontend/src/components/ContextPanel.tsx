import { ArrowUpRight, Thermometer, Droplets, MapPin, Wifi, WifiOff, Move } from "./Icon";
import { Link } from "react-router-dom";
import { useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fmtHum, fmtTemp, fmtTime, ago } from "../lib/format";
import { api, type Device, type PlanInfo, type Room, type Snapshot } from "../lib/api";

export type HistPoint = { at: string; min: number; max: number; avg: number };

type Props = {
  selection: string | null;
  snapshot: Snapshot | undefined;
  rooms: Room[];
  devices: Device[];
  plan: PlanInfo | undefined;
  roomNames: Record<string, string>;
  history: Record<string, HistPoint[]>;
  dewPoints: Record<string, number | null>;
  interiorMean: number | null;
  deviceMeta: Record<string, { name: string; enabled: boolean; sensor_type: string; has_humidity: boolean }>;
  isLive: boolean;
  onEditPosition: (deviceId: string) => void;
  onPlace: (deviceId: string) => void;
};

export function ContextPanel(p: Props) {
  const { selection, snapshot, rooms, devices, plan, roomNames, history, dewPoints, interiorMean, deviceMeta, isLive } = p;
  if (!selection) return <HomeSummary snapshot={snapshot} interiorMean={interiorMean} isLive={isLive} devices={devices} plan={plan} onPlace={p.onPlace} />;
  if (selection.startsWith("device:")) {
    const id = selection.slice(7);
    const d = snapshot?.devices.find((x) => x.device_id === id);
    const meta = deviceMeta[id];
    const dev = devices.find((x) => x.id === id);
    if (!dev || !meta) return <p className="text-[14px] text-ink-soft">Dispositiu no trobat.</p>;
    return <DevicePanel dev={dev} live={d} meta={meta} roomName={roomNames[dev.room_id ?? ""] ?? "Sense estança"}
      rooms={rooms} dew={dewPoints[id] ?? null} series={history[id] ?? []} onEditPosition={() => p.onEditPosition(id)} />;
  }
  const roomId = selection.slice(5);
  const room = rooms.find((r) => r.id === roomId);
  return <RoomPanel key={`${roomId}:${room?.ceiling_height_m ?? ""}:${room?.area_m2 ?? ""}`} roomId={roomId} room={room} name={roomNames[roomId] ?? roomId} snapshot={snapshot} devices={devices} />;
}

function useInvalidate() {
  const qc = useQueryClient();
  return () => Promise.all(["snapshot", "devices", "rooms", "placements", "plan"].map((k) => qc.invalidateQueries({ queryKey: [k] })));
}

/* ---------------------------------------------------------------- device */

function DevicePanel({ dev, live, meta, roomName, rooms, dew, series, onEditPosition }: {
  dev: Device; live: Snapshot["devices"][number] | undefined; meta: { name: string; enabled: boolean; sensor_type: string; has_humidity: boolean };
  roomName: string; rooms: Room[]; dew: number | null; series: HistPoint[]; onEditPosition: () => void;
}) {
  const refresh = useInvalidate();
  const placements = useQuery({ queryKey: ["placements", dev.id], queryFn: () => api.placements(dev.id) });
  const room = rooms.find((r) => r.id === dev.room_id);
  const ceiling = room?.ceiling_height_m ?? null;
  const temp = live?.temperature_c ?? null;
  const hum = meta.has_humidity ? live?.humidity_pct ?? null : null;
  const real = !!live?.is_real_reading;
  const place = useMutation({
    mutationFn: (body: Parameters<typeof api.placeDevice>[1]) => api.placeDevice(dev.id, body),
    onSuccess: refresh,
  });
  const posText = dev.position_x == null || dev.position_y == null ? "Sense posició al plànol"
    : `x ${dev.position_x.toFixed(4)} · y ${dev.position_y.toFixed(4)}` + (dev.physical_x_m != null && dev.physical_y_m != null
      ? ` · ${dev.physical_x_m.toFixed(2)} m · ${dev.physical_y_m.toFixed(2)} m` : "");

  return (
    <div className="flex h-full flex-col">
      <p className="text-[12px] text-ink-mute">{roomName} · {meta.sensor_type}{dev.is_exterior ? " · exterior" : ""}</p>
      <h2 className="mt-0.5 text-[20px] font-semibold tracking-[-0.02em]">{meta.name}</h2>

      <div className="mt-5 flex items-end gap-2">
        <span className={`num text-[56px] font-semibold leading-none tracking-[-0.04em] ${temp == null ? "dash-empty" : ""}`}>{fmtTemp(temp)}</span>
        <span className="num mb-1.5 text-[18px] text-ink-soft">°C</span>
      </div>
      <p className="text-[12px] text-ink-mute">{real ? "Lectura real" : "Sense lectura actual"}</p>
      <Sparkline series={series} />

      <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 text-[13px]">
        <Stat icon={<Droplets className="size-[14px]" />} label="Humitat" value={hum == null ? "—" : `${fmtHum(hum)} %`} />
        <Stat icon={<Thermometer className="size-[14px]" />} label="Punt de rosada" value={dew == null ? "—" : `${fmtTemp(dew)} °C`} />
        <Stat icon={real ? <Wifi className="size-[14px] text-good" /> : <WifiOff className="size-[14px] text-warn" />}
          label="Última lectura" value={`${fmtTime(live?.measured_at ?? null)} · ${ago(live?.measured_at ?? null)}`} />
        <Stat label="Estat" value={!meta.enabled ? "Desactivat" : real ? "En línia" : "Sense dades recents"} />
      </dl>

      <section className="mt-6 space-y-4 border-t border-line pt-5 text-[13px]" aria-label="Posició">
        <div className="flex items-start justify-between gap-3">
          <div><p className="text-ink-mute">Posició</p><p className="num mt-1 text-ink">{posText}</p></div>
          <button type="button" onClick={onEditPosition} disabled={dev.position_x == null}
            className="flex shrink-0 items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-[12px] text-ink-soft transition hover:text-ink disabled:opacity-40">
            <Move className="size-[13px]" /> Edita al plànol
          </button>
        </div>

        <HeightEditor value={dev.position_height_m} ceiling={ceiling}
          onSave={(h) => place.mutateAsync({ position_height_m: h })} busy={place.isPending} />

        <label className="flex items-center gap-2 text-ink-soft">
          <input type="checkbox" checked={dev.is_exterior} onChange={(e) => place.mutate({ is_exterior: e.target.checked, room_id: null })} />
          Exterior (fora de l'habitatge)
        </label>

        {!dev.is_exterior && (
          <label className="grid gap-1.5 text-ink-mute">Estança
            <select value={dev.room_manual ? dev.room_id ?? "" : ""} onChange={(e) => place.mutate({ room_id: e.target.value || null })}
              className="rounded-md bg-paper-2 px-2 py-1.5 text-ink">
              <option value="">Automàtica{dev.room_manual ? "" : ` (${roomName})`}</option>
              {rooms.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </label>
        )}

        <LocationText key={dev.id + (dev.location_description ?? "")} value={dev.location_description}
          onSave={(t) => place.mutateAsync({ location_description: t || null })} />
      </section>

      <section className="mt-6 border-t border-line pt-5 text-[13px]" aria-label="Historial de col·locacions">
        <p className="text-ink-mute">Historial de col·locació</p>
        <ol className="mt-3 space-y-2">
          {(placements.data ?? []).map((p) => (
            <li key={p.id} className="num grid grid-cols-[1fr_auto] gap-x-3 text-[12px]">
              <span className="text-ink-soft">{fmtTime(p.valid_from)} → {p.valid_to ? fmtTime(p.valid_to) : "actual"}</span>
              <span className="text-ink">{p.height_m == null ? "alçada —" : `${p.height_m.toFixed(2)} m`}</span>
              <span className="col-span-2 text-ink-mute">{p.is_exterior ? "exterior" : rooms.find((r) => r.id === p.room_id)?.name ?? "fora d'estança"}{p.room_manual ? " · manual" : ""}</span>
            </li>
          ))}
          {placements.data?.length === 0 && <li className="text-ink-mute">Sense historial.</li>}
        </ol>
      </section>

      <Link to={`/analitica?devices=${dev.id}`} className="mt-auto inline-flex items-center gap-1.5 self-start pt-6 text-[13px] font-medium text-accent transition hover:gap-2.5">
        Veure històric <ArrowUpRight className="size-[14px]" />
      </Link>
    </div>
  );
}

function HeightEditor({ value, ceiling, onSave, busy }: { value: number | null; ceiling: number | null; onSave: (h: number | null) => Promise<unknown>; busy: boolean }) {
  const [draft, setDraft] = useState(value == null ? "" : value.toFixed(2));
  const [err, setErr] = useState<string | null>(null);
  const hMax = ceiling ?? 3;
  const parsed = draft === "" ? null : Number(draft.replace(",", "."));
  const invalid = parsed != null && (!Number.isFinite(parsed) || parsed < 0 || parsed > 10);
  const aboveCeiling = parsed != null && ceiling != null && parsed > ceiling;
  return (
    <div>
      <div className="flex items-center justify-between">
        <p className="text-ink-mute">Alçada sobre el terra</p>
        <span className="num text-[12px] text-ink-mute">{value == null ? "No configurada" : `${value.toFixed(2)} m`}</span>
      </div>
      <div className="mt-2 flex items-center gap-2">
        <input type="number" step={0.01} min={0} max={10} inputMode="decimal" aria-label="Alçada en metres"
          value={draft} onChange={(e) => { setDraft(e.target.value); setErr(null); }}
          className="num w-24 rounded-md bg-paper-2 px-2 py-1.5 text-ink" />
        <span className="text-ink-mute">m</span>
        <input type="range" min={0} max={hMax} step={0.01} aria-label="Alçada (control lliscant)"
          value={parsed != null && Number.isFinite(parsed) ? Math.min(parsed, hMax) : 0}
          onChange={(e) => setDraft(Number(e.target.value).toFixed(2))} className="min-w-0 flex-1 accent-[var(--color-accent)]" />
        <button type="button" disabled={busy || invalid || aboveCeiling}
          onClick={async () => { try { await onSave(parsed); setErr(null); } catch (e) { setErr((e as Error).message); } }}
          className="rounded-full bg-ink px-3 py-1.5 text-[12px] text-paper transition disabled:opacity-40">Desa</button>
      </div>
      {aboveCeiling && <p className="mt-1.5 text-[12px] text-bad">Per sobre l'alçada lliure de l'estança ({ceiling} m).</p>}
      {err && <p className="mt-1.5 text-[12px] text-bad">{err}</p>}
      {value == null && !err && <p className="mt-1.5 text-[12px] text-ink-mute">Introdueix l'alçada real; no s'assumeix cap valor.</p>}
    </div>
  );
}

function LocationText({ value, onSave }: { value: string | null; onSave: (t: string) => Promise<unknown> }) {
  const [t, setT] = useState(value ?? "");
  return (
    <label className="grid gap-1.5 text-ink-mute">Descripció de la ubicació
      <span className="flex gap-2">
        <input value={t} maxLength={300} onChange={(e) => setT(e.target.value)} placeholder="p. ex. Sobre el moble, prop de la finestra"
          className="min-w-0 flex-1 rounded-md bg-paper-2 px-2 py-1.5 text-ink" />
        <button type="button" onClick={() => onSave(t)} className="rounded-full border border-line px-3 text-[12px] text-ink-soft hover:text-ink">Desa</button>
      </span>
    </label>
  );
}

/* ----------------------------------------------------------------- room */

function RoomPanel({ roomId, room, name, snapshot, devices }: {
  roomId: string; room: Room | undefined; name: string; snapshot: Snapshot | undefined; devices: Device[];
}) {
  const refresh = useInvalidate();
  const sensors = (snapshot?.devices ?? []).filter((d) => d.room_id === roomId && !d.is_exterior);
  const temps = sensors.map((d) => d.temperature_c).filter((v): v is number => v != null);
  const mean = temps.length ? temps.reduce((a, b) => a + b, 0) / temps.length : null;
  const spread = temps.length > 1 ? Math.max(...temps) - Math.min(...temps) : null;
  const update = useMutation({ mutationFn: (b: Parameters<typeof api.updateRoom>[1]) => api.updateRoom(roomId, b), onSuccess: refresh });
  const [ceiling, setCeiling] = useState(room?.ceiling_height_m?.toFixed(2) ?? "");
  const [area, setArea] = useState(room?.area_source === "manual" && room.area_m2 != null ? String(room.area_m2) : "");
  const [err, setErr] = useState<string | null>(null);
  const roomDevices = useMemo(() => devices.filter((d) => d.room_id === roomId), [devices, roomId]);

  const saveCeiling = async () => {
    try {
      await update.mutateAsync({ ceiling_height_m: ceiling === "" ? null : Number(ceiling.replace(",", ".")) });
      setErr(null);
    } catch (e) { setErr((e as Error).message); }
  };
  const saveArea = async (clear: boolean) => {
    try {
      await update.mutateAsync({ area_m2: clear || area === "" ? null : Number(area.replace(",", ".")) } as never);
      setErr(null);
    } catch (e) { setErr((e as Error).message); }
  };

  return (
    <div className="flex h-full flex-col">
      <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">Estança</p>
      <h2 className="mt-1 text-[22px] font-semibold tracking-[-0.02em]">{name}</h2>

      <div className="mt-5 flex items-end gap-2">
        <span className={`num text-[48px] font-semibold leading-none tracking-[-0.04em] ${mean == null ? "dash-empty" : ""}`}>{fmtTemp(mean)}</span>
        <span className="num mb-1 text-[16px] text-ink-soft">°C</span>
      </div>
      <p className="mt-2 text-[13px] text-ink-soft">{sensors.length === 0 ? "Sense sensor amb lectura actual. No es mostra cap temperatura estimada." : `${sensors.length} sensor${sensors.length > 1 ? "s" : ""} amb lectura`}</p>

      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-4 text-[13px]">
        <div>
          <dt className="text-ink-mute">Superfície útil</dt>
          <dd className="num mt-1">{room?.area_m2 == null ? "No disponible" : `${room.area_m2.toFixed(2)} m²`}
            {room?.area_source && <span className="ml-1 text-[11px] text-ink-mute">{room.area_source === "manual" ? "manual" : "calculada"}</span>}</dd>
        </div>
        <div>
          <dt className="text-ink-mute">Volum interior</dt>
          <dd className="num mt-1">{room?.volume_m3 == null ? "No disponible" : `${room.volume_m3.toFixed(2)} m³`}</dd>
        </div>
        <div>
          <dt className="text-ink-mute">Alçada lliure</dt>
          <dd className="num mt-1">{room?.ceiling_height_m == null ? "No configurada" : `${room.ceiling_height_m.toFixed(2)} m`}</dd>
        </div>
        <div>
          <dt className="text-ink-mute">Diferència entre sensors</dt>
          <dd className="num mt-1">{spread == null ? "—" : `${spread.toFixed(1)} °C`}</dd>
        </div>
      </dl>

      <section className="mt-6 space-y-4 border-t border-line pt-5 text-[13px]" aria-label="Edició de l'estança">
        <div className="flex items-end gap-2">
          <label className="grid flex-1 gap-1 text-ink-mute">Alçada lliure (m)
            <input type="number" step={0.01} min={1.5} max={6} value={ceiling} onChange={(e) => setCeiling(e.target.value)}
              className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
          <button type="button" onClick={saveCeiling} className="rounded-full bg-ink px-3 py-1.5 text-[12px] text-paper">Desa</button>
        </div>
        <div className="flex items-end gap-2">
          <label className="grid flex-1 gap-1 text-ink-mute">Superfície manual (m²)
            <input type="number" step={0.01} min={1} value={area} onChange={(e) => setArea(e.target.value)}
              className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
          <button type="button" onClick={() => saveArea(false)} className="rounded-full border border-line px-3 py-1.5 text-[12px] text-ink-soft">Desa</button>
          <button type="button" onClick={() => { setArea(""); saveArea(true); }} className="text-[12px] text-ink-mute hover:text-ink">Usa la calculada</button>
        </div>
        {err && <p className="text-[12px] text-bad">{err}</p>}
        {room?.ceiling_height_m == null && <p className="text-[12px] text-ink-mute">El volum requereix l'alçada lliure real.</p>}
      </section>

      <section className="mt-6 border-t border-line pt-5 text-[13px]" aria-label="Sensors de l'estança">
        <p className="text-ink-mute">Sensors</p>
        <ul className="mt-3 space-y-2">
          {roomDevices.map((d) => (
            <li key={d.id} className="num flex justify-between gap-3">
              <span>{d.name}</span>
              <span className="text-ink-soft">{d.position_height_m == null ? "alçada —" : `${d.position_height_m.toFixed(2)} m`}</span>
            </li>
          ))}
          {roomDevices.length === 0 && <li className="text-ink-mute">Cap sensor assignat.</li>}
        </ul>
      </section>

      <Link to={`/analitica?devices=${roomDevices.map((d) => d.id).join(",")}`} className="mt-auto inline-flex items-center gap-1.5 self-start pt-6 text-[13px] font-medium text-accent transition hover:gap-2.5">
        Històric de l'estança <ArrowUpRight className="size-[14px]" />
      </Link>
    </div>
  );
}

/* --------------------------------------------------------------- summary */

function Stat({ icon, label, value }: { icon?: ReactNode; label: string; value: string }) {
  return (
    <div>
      <dt className="flex items-center gap-1.5 text-ink-mute">{icon}{label}</dt>
      <dd className="num mt-1 text-[14px] text-ink">{value}</dd>
    </div>
  );
}

export function Sparkline({ series }: { series: HistPoint[] }) {
  if (series.length < 2) return <div className="mt-5 h-12 rounded-md bg-paper-2/60" aria-hidden />;
  const w = 280, h = 48;
  const lo = Math.min(...series.map((s) => s.min)), hi = Math.max(...series.map((s) => s.max));
  const span = hi - lo || 1;
  const x = (i: number) => (i / (series.length - 1)) * w;
  const y = (v: number) => h - ((v - lo) / span) * (h - 6) - 3;
  const d = series.map((s, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(s.avg).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="mt-5 h-12 w-full overflow-visible" role="img" aria-label="Tendència de les últimes 24 hores">
      <path d={d} fill="none" stroke="var(--color-accent)" strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function HomeSummary({ snapshot, interiorMean, isLive, devices, plan, onPlace }: {
  snapshot: Snapshot | undefined; interiorMean: number | null; isLive: boolean; devices: Device[]; plan: PlanInfo | undefined; onPlace: (id: string) => void;
}) {
  const devs = (snapshot?.devices ?? []).filter((d) => !d.is_exterior && d.temperature_c != null);
  const coldest = devs.reduce<(typeof devs)[number] | null>((a, d) => (!a || (d.temperature_c ?? 99) < (a.temperature_c ?? 99) ? d : a), null);
  const unplaced = devices.filter((d) => d.enabled && d.position_x == null);
  return (
    <div className="flex h-full flex-col">
      <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">{isLive ? "Ara" : "Instant seleccionat"}</p>
      <div className="mt-3 flex items-end gap-2">
        <span className={`num text-[64px] font-semibold leading-none tracking-[-0.04em] ${interiorMean == null ? "dash-empty" : ""}`}>{fmtTemp(interiorMean)}</span>
        <span className="num mb-2 text-[18px] text-ink-soft">°C</span>
      </div>
      <p className="mt-2 text-[13px] text-ink-soft">Temperatura interior mitjana · {devs.length} sensors amb lectura</p>

      <dl className="mt-8 space-y-4 text-[13px]">
        <div className="flex justify-between border-b border-line pb-3">
          <dt className="text-ink-mute">Estança més freda</dt>
          <dd className="num">{coldest ? `${coldest.name} · ${fmtTemp(coldest.temperature_c)} °C` : "—"}</dd>
        </div>
        <div className="flex justify-between border-b border-line pb-3">
          <dt className="text-ink-mute">Sensors</dt>
          <dd className="num">{snapshot ? `${snapshot.devices.filter((d) => d.is_real_reading).length}/${snapshot.devices.length} amb lectura` : "—"}</dd>
        </div>
      </dl>

      {unplaced.length > 0 && (
        <section className="mt-6 text-[13px]" aria-label="Sensors sense posició">
          <p className="text-ink-mute">Sense posició al plànol · arrossega'l o col·loca'l</p>
          <ul className="mt-2 space-y-1.5">
            {unplaced.map((d) => (
              <li key={d.id} draggable onDragStart={(e) => e.dataTransfer.setData("text/mesural-device", d.id)}
                className="flex cursor-grab items-center justify-between rounded-xl border border-dashed border-line px-3 py-2 active:cursor-grabbing">
                <span>{d.name}</span>
                <button type="button" onClick={() => onPlace(d.id)} className="text-[12px] text-accent">Col·loca</button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {plan && <PlanScale plan={plan} />}

      <p className="mt-auto flex items-center gap-2 pt-6 text-[12px] text-ink-mute">
        <MapPin className="size-[13px]" /> Selecciona una estança o un sensor per veure'n el detall.
      </p>
    </div>
  );
}

function PlanScale({ plan }: { plan: PlanInfo }) {
  const qc = useQueryClient();
  const [w, setW] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => api.setPlanScale({ plan_width_m: Number(w.replace(",", ".")) }),
    onSuccess: () => { setErr(null); qc.invalidateQueries({ queryKey: ["plan"] }); qc.invalidateQueries({ queryKey: ["rooms"] }); },
    onError: (e) => setErr((e as Error).message),
  });
  return (
    <section className="mt-6 border-t border-line pt-4 text-[12px]" aria-label="Escala del plànol">
      <p className="text-ink-mute">{plan.calibrated ? `Escala: ${plan.plan_width_m?.toFixed(2)} m d'ample` : "Escala no configurada"}</p>
      {!plan.calibrated && (
        <div className="mt-2 flex items-end gap-2">
          <label className="grid flex-1 gap-1 text-ink-mute">Amplada real del plànol (m)
            <input value={w} onChange={(e) => setW(e.target.value)} inputMode="decimal" className="num rounded-md bg-paper-2 px-2 py-1.5 text-ink" /></label>
          <button type="button" disabled={!w || save.isPending} onClick={() => save.mutate()} className="rounded-full bg-ink px-3 py-1.5 text-paper disabled:opacity-40">Calibra</button>
        </div>
      )}
      {err && <p className="mt-1 text-bad">{err}</p>}
      {!plan.calibrated && <p className="mt-1 text-ink-mute">Fins a configurar-la, les superfícies i els volums no es mostren.</p>}
    </section>
  );
}

export { Droplets };
