import { createElement, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AppleHomeConnection } from "../components/AppleHomeConnection";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Device } from "../lib/api";
import { ago, latestVersion } from "../lib/format";
import "esp-web-tools/dist/install-button.js";
import { Copy, Check, Plus, KeyRound, Ban } from "../components/Icon";

export function Devices() {
  const qc = useQueryClient();
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices });
  const rooms = useQuery({ queryKey: ["rooms"], queryFn: api.rooms });
  const [params] = useSearchParams();
  const [selected, setSelected] = useState<string | null>(() => params.get("selected"));
  const [creating, setCreating] = useState(false);
  const [issuedKey, setIssuedKey] = useState<{ device: string; key: string } | null>(null);
  const current = devices.data?.find((d) => d.id === selected) ?? null;

  return (
    <div className="mx-auto grid max-w-[1200px] gap-8 px-5 py-8 md:px-8 lg:grid-cols-[minmax(0,1fr)_400px]">
      <section>
        <header className="flex items-end justify-between">
          <div>
            <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">Gestió</p>
            <h1 className="mt-1 text-[26px] font-semibold tracking-[-0.02em]">Dispositius</h1>
          </div>
          <Link to="/dispositius/nou"
            className="flex items-center gap-1.5 rounded-full bg-ink px-4 py-2 text-[13px] font-medium text-paper transition hover:opacity-90">
            <Plus className="size-[14px]" /> Nou dispositiu
          </Link>
        </header>

        {devices.data?.length === 0 && (
          <div className="mt-16 text-center">
            <p className="text-[15px] text-ink-soft">Encara no hi ha dispositius.</p>
            <p className="mt-2 text-[13px] text-ink-mute">Crea el primer sensor per obtenir una clau i connectar-lo.</p>
          </div>
        )}

        <ul className="mt-8 divide-y divide-line">
          {(devices.data ?? []).map((d) => (
            <li key={d.id}>
              <button type="button" onClick={() => { setSelected(d.id); setCreating(false); }}
                className={`grid w-full grid-cols-[auto_1fr_auto] items-center gap-4 py-4 text-left transition hover:bg-surface/60 ${selected === d.id ? "bg-surface/70" : ""} px-2`}>
                <span className="size-2.5 rounded-full" style={{ background: d.color }} />
                <span>
                  <span className="block text-[15px] font-medium">{d.name}</span>
                  <span className="block text-[12px] text-ink-mute">{d.device_type} · {d.sensor_type} · {d.room_id ?? "sense estança"}</span>
                </span>
                <span className="num text-right text-[12px] text-ink-mute">
                  {d.enabled ? ago(d.last_seen_at) : "desactivat"}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>

      <aside className="rounded-3xl bg-surface p-6">
        {issuedKey && (
          <KeyBanner device={issuedKey.device} value={issuedKey.key} onClose={() => setIssuedKey(null)} />
        )}
        {creating && (
          <DeviceForm rooms={rooms.data ?? []} onDone={(res) => {
            setCreating(false);
            setSelected(res.device.id);
            setIssuedKey({ device: res.device.name, key: res.device_key });
            qc.invalidateQueries({ queryKey: ["devices"] });
          }} />
        )}
        {!creating && current && (
          <DeviceDetail key={current.id} device={current} rooms={rooms.data ?? []}
            onChanged={() => qc.invalidateQueries({ queryKey: ["devices"] })} />
        )}
        {!creating && !current && (
          <p className="text-[14px] leading-relaxed text-ink-soft">Selecciona un dispositiu per editar-lo o crea'n un de nou.</p>
        )}
      </aside>
    </div>
  );
}

function KeyBanner({ device, value, onClose }: { device: string; value: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="mb-6 rounded-2xl border border-warn/40 bg-warn/10 p-4" role="alert">
      <p className="text-[13px] font-medium">Clau de {device}</p>
      <p className="mt-1 text-[12px] text-ink-soft">Es mostra només aquesta vegada. Guarda-la a secrets.yaml del dispositiu.</p>
      <div className="mt-3 flex items-center gap-2">
        <code className="num min-w-0 flex-1 truncate rounded-md bg-surface px-2 py-1.5 text-[12px]">{value}</code>
        <button type="button" aria-label="Copia la clau" onClick={async () => { await navigator.clipboard.writeText(value); setCopied(true); }}
          className="grid size-8 place-items-center rounded-md bg-surface text-ink-soft hover:text-ink">
          {copied ? <Check className="size-[14px]" /> : <Copy className="size-[14px]" />}
        </button>
      </div>
      <button type="button" onClick={onClose} className="mt-3 text-[12px] text-ink-mute hover:text-ink">Ho he desat</button>
    </div>
  );
}

function DeviceForm({ rooms, onDone }: { rooms: Array<{ id: string; name: string }>; onDone: (r: { device: Device; device_key: string }) => void }) {
  const [form, setForm] = useState({ id: "", name: "", device_type: "ESP32", sensor_type: "DHT22", room_id: "", measurement_type: "ambient_interior", has_humidity: true, expected_interval_seconds: 60 });
  const create = useMutation({
    mutationFn: () => api.createDevice({ ...form, room_id: form.room_id || null, device_type: form.device_type as "ESP32", measurement_type: form.measurement_type as Device["measurement_type"] }),
    onSuccess: onDone,
  });
  const field = (k: keyof typeof form) => ({ value: String(form[k]), onChange: (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value }) });
  return (
    <form className="grid gap-4 text-[13px]" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <h2 className="text-[17px] font-semibold">Nou dispositiu</h2>
      <label className="grid gap-1">Identificador<input required pattern="[a-z0-9][a-z0-9-]{1,62}" placeholder="mesural-c" {...field("id")} className="rounded-md bg-paper-2 px-2.5 py-2" /></label>
      <label className="grid gap-1">Nom<input required {...field("name")} className="rounded-md bg-paper-2 px-2.5 py-2" /></label>
      <label className="grid gap-1">Microcontrolador
        <select {...field("device_type")} className="rounded-md bg-paper-2 px-2.5 py-2"><option>ESP32</option><option>ESP8266</option></select></label>
      <label className="grid gap-1">Sensor
        <select {...field("sensor_type")} className="rounded-md bg-paper-2 px-2.5 py-2"><option>DHT22</option><option>MCP9700</option><option>Altre</option></select></label>
      <label className="grid gap-1">Estança
        <select {...field("room_id")} className="rounded-md bg-paper-2 px-2.5 py-2"><option value="">Sense assignar</option>
          {rooms.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
      <label className="grid gap-1">Interval esperat (s)
        <input type="number" min={30} max={86400} {...field("expected_interval_seconds")} className="num rounded-md bg-paper-2 px-2.5 py-2" /></label>
      {create.isError && <p className="text-bad">No s'ha pogut crear el dispositiu.</p>}
      <button type="submit" disabled={create.isPending} className="mt-2 rounded-full bg-ink px-4 py-2.5 font-medium text-paper disabled:opacity-50">Crea i genera clau</button>
    </form>
  );
}

function DeviceDetail({ device, rooms, onChanged }: {
  device: Device; rooms: Array<{ id: string; name: string }>; onChanged: () => void;
}) {
  const [draft, setDraft] = useState({ name: device.name, room_id: device.room_id ?? "", expected_interval_seconds: device.expected_interval_seconds,
    temperature_offset: device.temperature_offset, humidity_offset: device.humidity_offset, installation_notes: device.installation_notes ?? "", color: device.color });
  const save = useMutation({
    mutationFn: () => api.updateDevice(device.id, { ...draft, room_id: draft.room_id || null, installation_notes: draft.installation_notes || null }),
    onSuccess: onChanged,
  });
  const toggle = useMutation({ mutationFn: () => api.updateDevice(device.id, { enabled: !device.enabled }), onSuccess: onChanged });
  const releases = useQuery({ queryKey: ["firmware"], queryFn: api.firmware });
  const [target, setTarget] = useState("");
  const available = (releases.data ?? []).filter((r) => r.profile_id === (device.profile_id ?? "esp32-dht22-gpio4")
    && !r.withdrawn && r.version !== device.firmware_version);
  const requestUpdate = useMutation({
    mutationFn: () => api.requestUpdate(device.id, target),
    onSuccess: () => { setTarget(""); onChanged(); },
  });
  const cancelUpdate = useMutation({ mutationFn: () => api.cancelUpdate(device.id), onSuccess: onChanged });
  const rotate = useMutation({ mutationFn: () => api.requestKeyRotation(device.id), onSuccess: onChanged });
  const appleHome = device.device_type === "Apple Home";
  const [appleKey, setAppleKey] = useState<string | undefined>();
  const replaceAppleKey = useMutation({ mutationFn: () => api.replaceAppleHomeKey(device.id), onSuccess: res => { setAppleKey(res.device_key); onChanged(); } });
  const revoke = useMutation({ mutationFn: () => api.revokeKey(device.id), onSuccess: () => { setAppleKey(undefined); onChanged(); } });
  return (
    <div className="grid gap-5 text-[13px]">
      <div>
        <h2 className="text-[18px] font-semibold">{device.name}</h2>
        <p className="num text-[12px] text-ink-mute">{device.id} · {device.active_credentials} clau(s) activa(des) · {device.last_seen_at ? `última connexió ${ago(device.last_seen_at)}` : "mai connectat"}</p>
      </div>
      <label className="grid gap-1">Nom<input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} className="rounded-md bg-paper-2 px-2.5 py-2" /></label>
      <label className="grid gap-1">Estança
        <select value={draft.room_id} onChange={(e) => setDraft({ ...draft, room_id: e.target.value })} className="rounded-md bg-paper-2 px-2.5 py-2">
          <option value="">Sense assignar</option>{rooms.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
      <div className="grid grid-cols-3 gap-3">
        <label className="grid gap-1">Interval (s)<input type="number" min={30} max={86400} value={draft.expected_interval_seconds} onChange={(e) => setDraft({ ...draft, expected_interval_seconds: Number(e.target.value) })} className="num rounded-md bg-paper-2 px-2.5 py-2" /></label>
        <label className="grid gap-1">Offset T (°C)<input type="number" step={0.1} value={draft.temperature_offset} onChange={(e) => setDraft({ ...draft, temperature_offset: Number(e.target.value) })} className="num rounded-md bg-paper-2 px-2.5 py-2" /></label>
        <label className="grid gap-1">Offset H (%)<input type="number" step={0.1} value={draft.humidity_offset} onChange={(e) => setDraft({ ...draft, humidity_offset: Number(e.target.value) })} className="num rounded-md bg-paper-2 px-2.5 py-2" /></label>
      </div>
      <label className="grid gap-1">Color<input type="color" value={draft.color} onChange={(e) => setDraft({ ...draft, color: e.target.value })} className="h-8 w-16 rounded-md bg-paper-2" /></label>
      <label className="grid gap-1">Notes d'instal·lació<textarea rows={3} value={draft.installation_notes} onChange={(e) => setDraft({ ...draft, installation_notes: e.target.value })} className="rounded-md bg-paper-2 px-2.5 py-2" /></label>
      <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className="rounded-full bg-ink px-4 py-2 font-medium text-paper disabled:opacity-50">Desa canvis</button>

      {appleHome ? <section className="grid gap-3 rounded-2xl bg-paper-2 p-4" aria-label="Apple Home"><h3 className="font-medium">Connexió amb Casa / Dreceres</h3><AppleHomeConnection deviceId={device.id} deviceKey={appleKey} /></section> : <FirmwarePanel device={device} available={available} target={target} setTarget={setTarget}
        onRequest={() => { if (window.confirm(`Actualitzar «${device.name}» a la versió ${target}? El dispositiu la descarregarà per HTTPS i la verificarà abans d'instal·lar-la.`)) requestUpdate.mutate(); }}
        onCancel={() => cancelUpdate.mutate()} busy={requestUpdate.isPending || cancelUpdate.isPending}
        error={requestUpdate.isError ? "No s'ha pogut sol·licitar l'actualització. Comprova que la versió està autoritzada." : null} />}

      <div className="flex flex-wrap gap-2 border-t border-line pt-4">
        {appleHome ? (
          <>
            <button type="button" disabled={replaceAppleKey.isPending} onClick={() => { if (window.confirm("Substituir la clau? L'antiga deixarà de funcionar fins que actualitzis Dreceres.")) replaceAppleKey.mutate(); }} className="flex items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-ink-soft hover:text-ink"><KeyRound className="size-[13px]" /> Regenera clau</button>
            <span className="basis-full text-[12px] text-ink-mute">La clau nova es mostra una sola vegada. Substitueix-la a la drecera d'Apple Home.</span>
            {replaceAppleKey.isError && <p role="alert" className="text-bad">No s'ha pogut regenerar la clau.</p>}
          </>
        ) : (
          <>
            <button type="button" onClick={() => rotate.mutate()} className="flex items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-ink-soft hover:text-ink"><KeyRound className="size-[13px]" /> Regenera clau</button>
            <span className="basis-full text-[12px] text-ink-mute">La nova clau es crea al dispositiu i es confirma en la següent lectura. Cap clau surt del servidor.</span>
          </>
        )}
        <button type="button" onClick={() => revoke.mutate()} className="flex items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-ink-soft hover:text-ink"><Ban className="size-[13px]" /> Revoca credencials</button>
        <button type="button" onClick={() => toggle.mutate()} className="rounded-full border border-line px-3 py-1.5 text-ink-soft hover:text-ink">{device.enabled ? "Desactiva" : "Activa"}</button>
      </div>
    </div>
  );
}

const UPDATE_TEXT: Record<string, string> = {
  requested: "Actualització sol·licitada. El dispositiu la descarregarà en la seva propera comunicació.",
  downloading: "Descarregant la nova versió. No desconnectis el dispositiu.",
  installing: "Instal·lant. El dispositiu es reiniciarà.",
  completed: "Actualitzat. El dispositiu confirma la versió nova.",
  failed: "L'actualització ha fallat. El dispositiu manté la versió anterior, que continua funcionant.",
};

function FirmwarePanel({ device, available, target, setTarget, onRequest, onCancel, busy, error }: {
  device: Device; available: Array<{ version: string; changelog: string }>; target: string; setTarget: (v: string) => void;
  onRequest: () => void; onCancel: () => void; busy: boolean; error: string | null;
}) {
  const active = device.update_state === "requested" || device.update_state === "downloading" || device.update_state === "installing";
  const state = device.update_state ?? null;
  const latestUsb = latestVersion(available);
  return (
    <section aria-label="Firmware" className="grid gap-3 rounded-2xl bg-paper-2 p-4">
      <p>Versió instal·lada: <span className="num font-medium">{device.firmware_version ?? "desconeguda"}</span></p>
      {state && device.target_firmware_version && (
        <p role="status" className="text-ink-soft">
          Versió objectiu <span className="num">{device.target_firmware_version}</span>. {UPDATE_TEXT[state] ?? ""}
          {state === "failed" && device.update_detail ? ` (${device.update_detail})` : ""}
        </p>
      )}
      {state === "completed" && !device.target_firmware_version && <p role="status" className="text-ink-soft">{UPDATE_TEXT.completed}</p>}
      {!active && latestUsb && (
        <div className="grid gap-2 rounded-xl bg-paper p-3">
          <p className="text-[13px] text-ink-soft">
            Actualització per USB a la versió {latestUsb.version}. Només escriu el bootloader, la taula de particions, l'àrea
            d'arrencada i l'aplicació: <strong>no esborra la Wi-Fi ni la identitat del dispositiu</strong>. Connecteu la placa
            per USB des d'aquest ordinador.
          </p>
          {createElement("esp-web-install-button", { manifest: `/api/firmware/${device.profile_id ?? "esp32-dht22-gpio4"}/${latestUsb.version}/update.json` })}
        </div>
      )}
      {active ? (
        <button type="button" onClick={onCancel} disabled={busy} className="w-fit rounded-full border border-line px-3 py-1.5 text-ink-soft hover:text-ink">Cancel·la l'actualització</button>
      ) : available.length === 0 ? (
        <p className="text-ink-mute">No hi ha cap versió autoritzada diferent per a aquest perfil.</p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <label className="grid gap-1">Versió
            <select value={target} onChange={(e) => setTarget(e.target.value)} className="rounded-md bg-paper px-2.5 py-2">
              <option value="">Tria una versió</option>
              {available.map((r) => <option key={r.version} value={r.version}>{r.version}{r.changelog ? ` · ${r.changelog}` : ""}</option>)}
            </select>
          </label>
          <button type="button" onClick={onRequest} disabled={!target || busy} className="rounded-full bg-ink px-4 py-2 font-medium text-paper disabled:opacity-50">Actualitza per OTA</button>
        </div>
      )}
      <p className="text-[12px] text-ink-mute">L'actualització és remota: no cal USB. Si la nova versió no arrenca, el dispositiu torna a la versió anterior automàticament.</p>
      {error && <p role="alert" className="text-bad">{error}</p>}
    </section>
  );
}
