import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Room } from "../lib/api";

type Point = [number, number];
const control = "rounded-xl border border-line bg-paper px-3 py-2 text-[13px]";
const primary = "rounded-full bg-ink px-4 py-2 text-paper text-[13px] disabled:opacity-40";
const secondary = "rounded-full border border-line px-3 py-1.5 text-[13px] disabled:opacity-40";
const pointsString = (p: Point[]) => p.map(([x, y]) => `${x * 1000},${y * 1000}`).join(" ");

export function PlanSettings() {
  const qc = useQueryClient();
  const plan = useQuery({ queryKey: ["plan"], queryFn: api.plan });
  const rooms = useQuery({ queryKey: ["rooms"], queryFn: api.rooms });
  const [file, setFile] = useState<File | null>(null);
  const [preserve, setPreserve] = useState(false);
  const [roomId, setRoomId] = useState("");
  const refresh = async () => {
    await Promise.all(["plan", "rooms", "devices", "placements", "snapshot"].map((k) =>
      qc.invalidateQueries({ queryKey: [k] })));
  };
  const upload = useMutation({
    mutationFn: () => api.uploadPlan(file!, preserve),
    onSuccess: async () => { setFile(null); setPreserve(false); await refresh(); },
  });
  const room = rooms.data?.find((r) => r.id === roomId);
  const image = plan.data?.image;

  return <section className="mx-auto w-full max-w-6xl space-y-6 p-5 md:p-8">
    <div><h1 className="text-2xl font-semibold">Configuració de l'habitatge</h1>
      <p className="mt-1 text-[13px] text-ink-mute">El plànol i les estances es desen a la teva instal·lació.</p></div>
    <section className="space-y-3 rounded-2xl border border-line bg-surface p-5">
      <h2 className="font-semibold">Plànol</h2>
      <label className="grid max-w-lg gap-1 text-[13px]">Imatge PNG, JPEG o WebP (màxim 5 MiB)
        <input key={image ?? "empty"} type="file" accept="image/png,image/jpeg,image/webp" className={control}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      {(image || (rooms.data?.length ?? 0) > 0) && <label className="flex items-start gap-2 text-[13px] text-ink-soft">
        <input type="checkbox" className="mt-1" checked={preserve} onChange={(e) => setPreserve(e.target.checked)} />
        Confirmo que el nou plànol conserva exactament l'enquadrament i la distribució existents, incloses les posicions dels sensors.
      </label>}
      <button className={primary} disabled={!file || upload.isPending || ((!!image || (rooms.data?.length ?? 0) > 0) && !preserve)}
        onClick={() => upload.mutate()}>{upload.isPending ? "Pujant…" : image ? "Substitueix el plànol" : "Puja el plànol"}</button>
      {upload.isError && <p role="alert" className="text-[13px] text-bad">{upload.error.message}</p>}
      {image && plan.data && <Scale key={image + String(plan.data.plan_width_m)} width={plan.data.plan_width_m} refresh={refresh} />}
    </section>
    {image && rooms.data && <section className="space-y-4 rounded-2xl border border-line bg-surface p-5">
      <h2 className="font-semibold">Estances</h2>
      <label className="grid max-w-sm gap-1 text-[13px]">Selecciona una estança
        <select className={control} value={roomId} onChange={(e) => setRoomId(e.target.value)}>
          <option value="">Nova estança</option>
          {rooms.data.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
      </label>
      <RoomEditor key={roomId + image} room={room} rooms={rooms.data} image={image}
        refresh={refresh} onSaved={setRoomId} />
    </section>}
    {(plan.isError || rooms.isError) && <p role="alert" className="text-bad">No s'ha pogut carregar la configuració.</p>}
  </section>;
}

function Scale({ width, refresh }: { width: number | null; refresh: () => Promise<void> }) {
  const [value, setValue] = useState(width == null ? "" : String(width));
  const mutation = useMutation({ mutationFn: () => api.setPlanScale({ plan_width_m: Number(value) }), onSuccess: refresh });
  return <form className="mt-4 flex flex-wrap items-end gap-3 border-t border-line pt-4" onSubmit={(e) => { e.preventDefault(); mutation.mutate(); }}>
    <label className="grid gap-1 text-[13px]">Amplada real del plànol (m)
      <input className={control} type="number" step="0.01" min="0.51" max="199.99" value={value}
        onChange={(e) => setValue(e.target.value)} required />
    </label>
    <button className={secondary} disabled={mutation.isPending}>Desa l'escala</button>
    {mutation.isError && <p role="alert" className="text-[13px] text-bad">{mutation.error.message}</p>}
  </form>;
}

function RoomEditor({ room, rooms, image, refresh, onSaved }: {
  room: Room | undefined; rooms: Room[]; image: string; refresh: () => Promise<void>; onSaved: (id: string) => void;
}) {
  const [name, setName] = useState(room?.name ?? "");
  const [points, setPoints] = useState<Point[]>(room?.polygon ?? []);
  const [height, setHeight] = useState(room?.ceiling_height_m == null ? "" : String(room.ceiling_height_m));
  const [area, setArea] = useState(room?.area_source === "manual" ? String(room.area_m2 ?? "") : "");
  const save = useMutation({
    mutationFn: () => {
      const body = { name: name.trim(), polygon: points, ceiling_height_m: height ? Number(height) : null, area_m2: area ? Number(area) : null };
      return room ? api.updateRoom(room.id, body) : api.createRoom(body);
    },
    onSuccess: async (r) => { await refresh(); onSaved(r.id); },
  });
  return <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }} className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_250px]">
    <div className="min-w-0">
      <p className="mb-2 text-[13px] text-ink-soft">Fes clic als vèrtexs de l'estança en ordre. Per redibuixar-la, esborra els punts.</p>
      <div className="relative overflow-hidden rounded-xl border border-line">
        <img src={image} alt="Plànol per dibuixar estances" className="block h-auto w-full" draggable={false} />
        <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label="Editor gràfic de polígons"
          className="absolute inset-0 h-full w-full cursor-crosshair"
          onClick={(e) => {
            const b = e.currentTarget.getBoundingClientRect();
            const p: Point = [Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)), Math.min(1, Math.max(0, (e.clientY - b.top) / b.height))];
            if (points.length < 200) setPoints((old) => [...old, p]);
          }}>
          {rooms.filter((r) => r.id !== room?.id && r.polygon).map((r) =>
            <polygon key={r.id} points={pointsString(r.polygon!)} fill="#64748b" fillOpacity=".15" stroke="#64748b" strokeWidth="2" vectorEffect="non-scaling-stroke" />)}
          <polygon points={pointsString(points)} fill="#007fff" fillOpacity=".22" stroke="#007fff" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          {points.map(([x, y], i) => <circle key={i} cx={x * 1000} cy={y * 1000} r="5" fill="#007fff" stroke="white" strokeWidth="2" />)}
        </svg>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" className={secondary} disabled={!points.length} onClick={() => setPoints((p) => p.slice(0, -1))}>Desfés el punt</button>
        <button type="button" className={secondary} disabled={!points.length} onClick={() => setPoints([])}>Esborra els punts</button>
        <span className="text-[13px] text-ink-mute">{points.length} punts</span>
      </div>
    </div>
    <div className="space-y-3">
      <label className="grid gap-1 text-[13px]">Nom<input className={control} value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} /></label>
      <label className="grid gap-1 text-[13px]">Alçada lliure (m)<input type="number" className={control} min="1.5" max="6" step="0.01" value={height} onChange={(e) => setHeight(e.target.value)} /></label>
      <label className="grid gap-1 text-[13px]">Superfície manual (m², opcional)<input className={control} type="number" min="1" max="5000" step="0.01" value={area} onChange={(e) => setArea(e.target.value)} /></label>
      <button className={primary} disabled={points.length < 3 || !name.trim() || save.isPending}>Desa l'estança</button>
      {save.isError && <p className="text-[13px] text-bad" role="alert">{save.error.message}</p>}
      {save.isSuccess && <p role="status" className="text-[13px] text-good">Estança desada.</p>}
    </div>
  </form>;
}
