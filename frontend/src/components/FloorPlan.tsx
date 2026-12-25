import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Minus, Plus, RotateCcw } from "./Icon";
import { normalise, scaleColor, type ScaleLimits } from "../lib/thermal";
import type { PlanInfo, Room, Snapshot } from "../lib/api";
import { fmtHum, fmtTemp } from "../lib/format";

export type ViewMode = "temperature" | "humidity" | "dewpoint" | "variation" | "sensors";

/** Position being edited or placed, normalised 0..1 of the plan image. */
export type Draft = { deviceId: string; x: number; y: number };

type Props = {
  plan: PlanInfo;
  snapshot: Snapshot | undefined;
  rooms: Room[];
  mode: ViewMode;
  limits: ScaleLimits;
  estimates: boolean;
  selected: string | null; // "room:<id>" | "device:<id>"
  onSelect: (sel: string | null) => void;
  dewPoints?: Record<string, number | null>;
  deviation?: Record<string, number | null>;
  draft: Draft | null;
  onDraft: (d: Draft | null) => void;
  /** Click-to-place: when set, the next click on the plan places this device. */
  placing: string | null;
  onPlaceAt: (deviceId: string, x: number, y: number) => void;
};

const VB_W = 1000;
const FIT = 0.85; // default share of the drawing area
const MAX_ZOOM = 6;
const DRAG_THRESHOLD_PX = 6;

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export function FloorPlan({ plan, snapshot, rooms, mode, limits, estimates, selected, onSelect, dewPoints, deviation,
  draft, onDraft, placing, onPlaceAt }: Props) {
  const aspect = (plan.image_height ?? 1) / (plan.image_width ?? 1);
  const VB_H = VB_W * aspect;
  const frameRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [frame, setFrame] = useState({ w: 0, h: 0 });
  const [view, setView] = useState({ z: 1, tx: 0, ty: 0 });
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ startX: number; startY: number; moved: boolean; startTx: number; startTy: number; pinch: number | null; z0: number } | null>(null);
  const dragging = useRef<string | null>(null);

  useLayoutEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const measure = () => setFrame({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Base size: the plan occupies FIT of the frame, centred, aspect preserved (visual scale only).
  const base = useMemo(() => {
    const w = Math.min(frame.w * FIT, (frame.h * FIT) / aspect);
    return { w: Math.max(0, w), h: Math.max(0, w * aspect) };
  }, [frame, aspect]);

  // Pan limits: only when the zoomed plan is larger than the frame; the plan never leaves the frame.
  const limits2 = (z: number) => ({
    x: base.w * z > frame.w ? (base.w * z - frame.w) / 2 : 0,
    y: base.h * z > frame.h ? (base.h * z - frame.h) / 2 : 0,
  });
  const setZoom = (z: number, tx = view.tx, ty = view.ty) => {
    const zz = clamp(z, 1, MAX_ZOOM);
    const l = limits2(zz);
    setView({ z: zz, tx: clamp(tx, -l.x, l.x), ty: clamp(ty, -l.y, l.y) });
  };
  useEffect(() => { setZoom(view.z); /* re-clamp after resize */ }, [frame.w, frame.h, aspect]); // eslint-disable-line react-hooks/exhaustive-deps

  const roomsDrawn = rooms.filter((r) => r.polygon && r.polygon.length >= 3);
  const toSvg = (pts: number[][]) => pts.map(([x = 0, y = 0]) => `${(x * VB_W).toFixed(2)},${(y * VB_H).toFixed(2)}`).join(" ");

  const interior = (snapshot?.devices ?? []).filter((d) => !d.is_exterior && d.room_id);
  // Real readings only: a room is coloured only when a sensor inside it reports a current value.
  const roomMean = useMemo(() => {
    const acc: Record<string, number[]> = {};
    for (const d of interior) {
      const v = valueFor(d, mode, dewPoints, deviation);
      if (v == null || !d.room_id) continue;
      (acc[d.room_id] ??= []).push(v);
    }
    return Object.fromEntries(Object.entries(acc).map(([k, vs]) => [k, vs.reduce((a, b) => a + b, 0) / vs.length]));
  }, [interior, mode, dewPoints, deviation]);

  const colour = (v: number) => {
    if (mode === "humidity") return scaleColor(normalise(v, { min: 35, max: 75 }));
    if (mode === "variation") return scaleColor(normalise(v, { min: -3, max: 3 }));
    return scaleColor(normalise(v, limits));
  };

  // ---- pointer handling: pan, pinch, click, marker drag ----------------------------------------
  const stagePoint = (clientX: number, clientY: number) => {
    const r = stageRef.current!.getBoundingClientRect(); // already includes zoom and pan
    return { u: clamp((clientX - r.left) / r.width, 0, 1), v: clamp((clientY - r.top) / r.height, 0, 1) };
  };

  const onPointerDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-marker]")) return;
    // Pointer capture is taken only once a pan starts, so plain clicks still reach rooms and markers.
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()] as { x: number; y: number }[];
      gesture.current = { startX: 0, startY: 0, moved: true, startTx: view.tx, startTy: view.ty,
        pinch: Math.hypot(a!.x - b!.x, a!.y - b!.y), z0: view.z };
    } else {
      gesture.current = { startX: e.clientX, startY: e.clientY, moved: false, startTx: view.tx, startTy: view.ty, pinch: null, z0: view.z };
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const g = gesture.current;
    if (!g) return;
    if (pointers.current.size >= 2 && g.pinch) {
      const [a, b] = [...pointers.current.values()] as { x: number; y: number }[];
      const d = Math.hypot(a!.x - b!.x, a!.y - b!.y);
      setZoom(g.z0 * (d / g.pinch));
      return;
    }
    const dx = e.clientX - g.startX, dy = e.clientY - g.startY;
    if (!g.moved && Math.hypot(dx, dy) > DRAG_THRESHOLD_PX) {
      g.moved = true;
      (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    }
    if (g.moved && view.z > 1) setZoom(view.z, g.startTx + dx, g.startTy + dy);
  };

  const onPointerUp = (e: React.PointerEvent) => {
    const g = gesture.current;
    pointers.current.delete(e.pointerId);
    if (pointers.current.size === 0) gesture.current = null;
    if (!g || g.moved || pointers.current.size > 0) return;
    const onHit = (e.target as HTMLElement).closest("[data-marker],.room-hit");
    if (placing) {
      const { u, v } = stagePoint(e.clientX, e.clientY);
      onPlaceAt(placing, u, v);
    } else if (!onHit && !draft) {
      onSelect(null);
    }
  };

  // Marker drag in editing mode: draft follows the pointer in plan coordinates.
  const startMarkerDrag = (e: React.PointerEvent, deviceId: string) => {
    if (!draft || draft.deviceId !== deviceId) return;
    e.stopPropagation();
    dragging.current = deviceId;
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
  };
  const moveMarkerDrag = (e: React.PointerEvent) => {
    if (!dragging.current || !draft) return;
    const { u, v } = stagePoint(e.clientX, e.clientY);
    onDraft({ deviceId: draft.deviceId, x: u, y: v });
  };
  const endMarkerDrag = () => { dragging.current = null; };

  const nudge = (e: React.KeyboardEvent) => {
    if (!draft) return;
    const step = e.shiftKey ? 0.001 : 0.005;
    const map: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const m = map[e.key];
    if (!m) return;
    e.preventDefault();
    onDraft({ deviceId: draft.deviceId, x: clamp(draft.x + m[0], 0, 1), y: clamp(draft.y + m[1], 0, 1) });
  };

  const markers = (snapshot?.devices ?? []).filter((d) => d.position_x != null && d.position_y != null);
  const zoomBy = (f: number) => setZoom(view.z * f);

  return (
    <div ref={frameRef} className="floor-plan relative h-full min-h-[360px] w-full touch-none overflow-hidden rounded-[28px]"
      onDragOver={(e) => { if (e.dataTransfer.types.includes("text/mesural-device")) e.preventDefault(); }}
      onDrop={(e) => {
        const id = e.dataTransfer.getData("text/mesural-device");
        if (!id) return;
        e.preventDefault();
        const { u, v } = stagePoint(e.clientX, e.clientY);
        onPlaceAt(id, u, v);
      }}
      onPointerDown={onPointerDown} onPointerMove={(e) => { onPointerMove(e); moveMarkerDrag(e); }}
      onPointerUp={(e) => { onPointerUp(e); endMarkerDrag(); }} onPointerCancel={(e) => { pointers.current.delete(e.pointerId); endMarkerDrag(); gesture.current = null; }}
      onWheel={(e) => { if (e.ctrlKey || e.metaKey || e.deltaY) { e.preventDefault(); setZoom(view.z * (e.deltaY < 0 ? 1.12 : 1 / 1.12)); } }}
      onKeyDown={nudge}
      style={{ cursor: placing ? "crosshair" : view.z > 1 ? "grab" : "default" }}>
      <div ref={stageRef} data-stage className="absolute"
        style={{
          left: (frame.w - base.w) / 2, top: (frame.h - base.h) / 2, width: base.w, height: base.h,
          transform: `translate(${view.tx}px, ${view.ty}px) scale(${view.z})`, transformOrigin: "50% 50%",
          transition: dragging.current || gesture.current?.moved ? "none" : "transform 380ms cubic-bezier(.2,.7,.2,1)",
        }}>
        {/* Layer 1: architectural image, untouched */}
        <img src={plan.image ?? undefined} alt="Plànol de l'habitatge" draggable={false}
          className="pointer-events-none absolute inset-0 h-full w-full select-none" />

        {/* Layers 2–4: rooms, thermal overlay, interaction — all share the plan coordinate system */}
        <svg viewBox={`0 0 ${VB_W} ${VB_H}`} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden={false}>
          <defs>
            {roomsDrawn.map((r) => (
              <clipPath id={`clip-${r.id}`} key={r.id}><polygon points={toSvg(r.polygon!)} /></clipPath>
            ))}
            <radialGradient id="estimate-halo">
              <stop offset="0%" stopColor="currentColor" stopOpacity="0.9" />
              <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
            </radialGradient>
          </defs>

          <g id="thermal-overlay">
            {roomsDrawn.map((r) => {
              const v = roomMean[r.id];
              if (v == null) return null; // no sensor: neutral, never estimated
              const here = interior.filter((d) => d.room_id === r.id);
              return (
                <g key={r.id} clipPath={`url(#clip-${r.id})`}>
                  <polygon points={toSvg(r.polygon!)} fill={colour(v)} className="thermal-fill" />
                  {estimates && here.length > 1 && here.map((d) => {
                    const dv = valueFor(d, mode, dewPoints, deviation);
                    if (dv == null || d.position_x == null || d.position_y == null) return null;
                    return (
                      <circle key={d.device_id} cx={d.position_x * VB_W} cy={d.position_y * VB_H} r={150}
                        fill="url(#estimate-halo)" style={{ color: colour(dv) }} opacity={0.35} className="estimate" />
                    );
                  })}
                </g>
              );
            })}
          </g>

          <g id="room-outlines">
            {roomsDrawn.map((r) => (
              <polygon key={r.id} points={toSvg(r.polygon!)}
                className={`room-outline ${selected === `room:${r.id}` ? "is-selected" : ""}`} />
            ))}
          </g>
        </svg>

        {/* Room hit areas: separate layer so clicks never reach markers' layer */}
        <svg viewBox={`0 0 ${VB_W} ${VB_H}`} className="pointer-events-none absolute inset-0 h-full w-full" aria-label="Estances">
          {roomsDrawn.map((r) => (
            <polygon key={r.id} points={toSvg(r.polygon!)} className="room-hit" role="button" tabIndex={0}
              aria-label={r.name}
              onClick={(e) => { e.stopPropagation(); if (!placing) onSelect(`room:${r.id}`); }}
              onKeyDown={(e) => { if (e.key === "Enter") onSelect(`room:${r.id}`); }}>
              <title>{r.name}</title>
            </polygon>
          ))}
        </svg>

        {/* Layer 5: sensor markers, positioned in plan percentages */}
        {markers.map((d) => {
          const isDraft = draft?.deviceId === d.device_id;
          const x = isDraft && draft ? draft.x : d.position_x ?? 0;
          const y = isDraft && draft ? draft.y : d.position_y ?? 0;
          const isSel = selected === `device:${d.device_id}`;
          const v = mode === "humidity" ? `${fmtHum(d.humidity_pct)} %` : `${fmtTemp(d.temperature_c)} °C`;
          return (
            <button key={d.device_id} type="button" data-marker={d.device_id}
              onPointerDown={(e) => startMarkerDrag(e, d.device_id)}
              onClick={(e) => { e.stopPropagation(); if (!draft) onSelect(`device:${d.device_id}`); }}
              className={`pointer-events-auto absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-full border px-2 py-1 text-left shadow-sm backdrop-blur-md transition-[border-color,background-color] duration-300 sm:px-2.5
                ${isDraft ? "cursor-grab ring-2 ring-accent ring-offset-2 ring-offset-paper" : ""}
                ${isSel || isDraft ? "border-accent bg-accent text-white" : "border-line bg-surface/85 text-ink hover:border-accent"}
                ${d.is_real_reading ? "" : "border-dashed opacity-60"}`}
              style={{ left: `${x * 100}%`, top: `${y * 100}%`, touchAction: "none" }}
              aria-label={`${d.name}: ${v}`}>
              <span className="num block text-[11px] font-semibold leading-none sm:text-[12px]">{v}</span>
              <span className="mt-1 hidden items-center gap-1 text-[10px] leading-none opacity-75 sm:flex">
                <span className={`inline-block size-1.5 rounded-full ${d.is_real_reading ? "bg-good" : "bg-warn"}`} />
                {d.name}
              </span>
            </button>
          );
        })}
      </div>

      {/* Compact floating view controls */}
      <div className="absolute bottom-3 right-3 flex items-center gap-1 rounded-full border border-line bg-surface/90 p-1 shadow-sm backdrop-blur-md">
        <button type="button" aria-label="Allunya" onClick={() => zoomBy(1.25)} className="grid size-8 place-items-center rounded-full text-ink-soft hover:bg-paper-2"><Plus className="size-[15px]" /></button>
        <button type="button" aria-label="Allunya menys" onClick={() => zoomBy(1 / 1.25)} className="grid size-8 place-items-center rounded-full text-ink-soft hover:bg-paper-2"><Minus className="size-[15px]" /></button>
        <button type="button" aria-label="Restaura la vista" onClick={() => setView({ z: 1, tx: 0, ty: 0 })} className="grid size-8 place-items-center rounded-full text-ink-soft hover:bg-paper-2"><RotateCcw className="size-[14px]" /></button>
      </div>
    </div>
  );
}

function valueFor(d: Snapshot["devices"][number], mode: ViewMode,
  dew?: Record<string, number | null>, dev?: Record<string, number | null>): number | null {
  if (mode === "humidity") return d.humidity_pct;
  if (mode === "dewpoint") return dew?.[d.device_id] ?? null;
  if (mode === "variation") return dev?.[d.device_id] ?? null;
  return d.temperature_c;
}

