import { createElement, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Device } from "../lib/api";
import { ago, latestVersion } from "../lib/format";
import { readPairingCode, serialApi } from "../lib/serialPairing";
import { AppleHomeConnection } from "../components/AppleHomeConnection";

// The install button is the ESP Web Tools web component (Web Serial, Chrome/Edge). Imported for its side effect.
import "esp-web-tools/dist/install-button.js";

const STEPS = ["Material", "Identificació", "Instal·lació per USB", "Vinculació", "Primera lectura", "Ubicació"] as const;
const PROFILE_ID = "esp32-dht22-gpio4";

const DEVICE_ID_RE = /^[a-z0-9][a-z0-9-]{1,62}$/;

export function slugify(name: string): string {
  const s = name.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 62);
  return /^[a-z0-9]/.test(s) && s.length >= 2 ? s : "";
}

export function Provisioning() {
  const [step, setStep] = useState(0);
  const [appleHome, setAppleHome] = useState(false);
  const [name, setName] = useState("");
  const [deviceId, setDeviceId] = useState("");
  const [deviceIdTouched, setDeviceIdTouched] = useState(false);
  const [color, setColor] = useState("#0a84ff");
  const [interval, setInterval] = useState(60);
  const [pairingId, setPairingId] = useState<string | null>(null);
  const [claimedId, setClaimedId] = useState<string | null>(null);

  const suggested = useMemo(() => slugify(name), [name]);
  const effectiveId = deviceIdTouched ? deviceId : suggested;
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: api.profiles });
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices });
  const [recover, setRecover] = useState(false);
  const idValid = DEVICE_ID_RE.test(effectiveId);
  const existing = devices.data?.find((d) => d.id === effectiveId);
  const firmware = useQuery({ queryKey: ["firmware"], queryFn: api.firmware });
  // The installer always offers the newest authorised release of this profile, never the first one in the list.
  const release = latestVersion((firmware.data ?? []).filter((f) => f.profile_id === PROFILE_ID && !f.withdrawn && f.factory_available));
  const profile = profiles.data?.find((p) => p.id === PROFILE_ID);

  if (appleHome) return <AppleHomeProvisioning onBack={() => setAppleHome(false)} />;

  return (
    <div className="mx-auto grid max-w-[880px] gap-8 px-5 py-8 md:px-8">
      <header>
        <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">Gestió · Nou dispositiu</p>
        <h1 className="mt-1 text-[26px] font-semibold tracking-[-0.02em]">Afegeix un sensor</h1>
        <ol className="mt-5 flex flex-wrap gap-2 text-[12px]" aria-label="Passos">
          {STEPS.map((label, i) => (
            <li key={label} aria-current={i === step ? "step" : undefined}
              className={`rounded-full px-3 py-1 ${i === step ? "bg-ink text-paper" : i < step ? "bg-surface text-ink" : "bg-paper-2 text-ink-mute"}`}>
              {i + 1}. {label}
            </li>
          ))}
        </ol>
      </header>

      {step === 0 && (
        <Section title="Què necessites" onNext={() => setStep(1)}>
          <button type="button" onClick={() => setAppleHome(true)} className="flex flex-col items-start gap-1 rounded-2xl border border-line p-4 text-left hover:bg-paper-2">
            <span className="font-medium">Apple Home / HomePod</span>
            <span className="text-[13px] text-ink-soft">Connecta un sensor de Casa amb Dreceres, sense USB ni firmware.</span>
          </button>
          <h3 className="text-[15px] font-medium">ESP32 + DHT22</h3>
          <ol className="grid gap-3 text-[14px] text-ink-soft">
            <li>Una placa ESP32 amb flaix de 4 MB.</li>
            <li>Un sensor DHT22 (AM2302).</li>
            <li>Un cable USB que transmeti dades (no només de càrrega).</li>
            <li>Un ordinador amb <strong>Chrome</strong> o <strong>Edge</strong>. Firefox i Safari no són compatibles amb la instal·lació per USB.</li>
            <li>La xarxa Wi-Fi de 2,4 GHz de casa.</li>
          </ol>
          <Wiring />
          {profile && (
            <p className="text-[13px] text-ink-mute">Perfil: {profile.name} · GPIO{profile.default_gpio} · interval mínim {profile.min_interval_seconds} s</p>
          )}
        </Section>
      )}

      {step === 1 && (
        <Section title="Identifica el dispositiu" onBack={() => setStep(0)} onNext={() => setStep(2)}
          nextDisabled={!idValid || !name.trim() || !profile?.firmware_built || (Boolean(existing) && !recover)}>
          <label className="grid gap-1.5 text-[13px]">Nom
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} placeholder="Mesural C"
              className="rounded-xl bg-paper-2 px-3 py-2.5 text-[15px]" />
          </label>
          <label className="grid gap-1.5 text-[13px]">Identificador
            <input value={effectiveId} onChange={(e) => { setDeviceId(e.target.value); setDeviceIdTouched(true); }}
              className="num rounded-xl bg-paper-2 px-3 py-2.5 text-[15px]" aria-describedby="id-help" />
            <span id="id-help" className="text-[12px] text-ink-mute">Minúscules, xifres i guions. Es proposa a partir del nom.</span>
          </label>
          <div className="grid grid-cols-2 gap-4">
            <label className="grid gap-1.5 text-[13px]">Color
              <input type="color" value={color} onChange={(e) => setColor(e.target.value)} className="h-10 w-20 rounded-md bg-paper-2" />
            </label>
            <label className="grid gap-1.5 text-[13px]">Interval de lectura (s)
              <input type="number" min={profile?.min_interval_seconds ?? 30} value={interval}
                onChange={(e) => setInterval(Number(e.target.value))} className="num rounded-xl bg-paper-2 px-3 py-2.5" />
            </label>
          </div>
          {effectiveId && !idValid && (
            <p role="alert" className="text-[13px] text-bad">L'identificador ha de tenir de 2 a 63 caràcters: minúscules, xifres i guions, i no pot començar per guió.</p>
          )}
          {existing && (
            <div role="alert" className="grid gap-2 rounded-2xl bg-paper-2 p-4 text-[13px]">
              <p>Ja existeix un dispositiu amb aquest identificador («{existing.name}»). Pots <strong>recuperar-lo</strong>: es conserven
                tot l'històric, les estances i la ubicació, i la clau antiga deixa de funcionar en vincular-lo.</p>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={recover} onChange={(e) => setRecover(e.target.checked)} />
                Vull recuperar aquest dispositiu i substituir-ne la clau
              </label>
            </div>
          )}
          {!profile?.firmware_built && <p className="text-[13px] text-bad">Aquest perfil encara no té firmware compilat.</p>}
        </Section>
      )}

      {step === 2 && (
        <Section title="Instal·la el firmware per USB" onBack={() => setStep(1)} onNext={() => setStep(3)}
          nextDisabled={!release} nextLabel="Ja està instal·lat">
          <p className="rounded-2xl bg-paper-2 p-4 text-[13px]">Abans de continuar, <strong>tanca la finestra d'instal·lació</strong>: només una aplicació pot tenir el port USB obert.</p>
          {!release && <p className="text-[13px] text-bad">No hi ha firmware autoritzat per a aquest perfil. Demana al responsable que publiqui una versió.</p>}
          <ol className="grid gap-2 text-[14px] text-ink-soft">
            <li>1. Connecta la placa per USB a l'ordinador.</li>
            <li>2. Prem «Instal·la» i tria el port sèrie de la placa (sol dir «USB-SERIAL» o «CP210x»).</li>
            <li>3. Espera a que la barra arribi al final. No desconnectis el cable.</li>
            <li>4. Si la finestra ofereix configurar la Wi-Fi, introdueix la xarxa de 2,4 GHz i la contrasenya.</li>
          </ol>
          {release && (
            <div className="rounded-2xl bg-paper-2 p-4">
              {createElement("esp-web-install-button", {
                manifest: `/api/firmware/${PROFILE_ID}/${release.version}/install.json`,
              })}
              <p className="mt-2 text-[12px] text-ink-mute">Versió {release.version} · SHA-256 {release.sha256.slice(0, 16)}…</p>
            </div>
          )}
        </Section>
      )}

      {step === 3 && (
        <LinkStep onBack={() => setStep(2)} onPaired={(id) => setPairingId(id)} pairingId={pairingId}
          onClaim={async () => {
            if (!pairingId) return;
            const dev = await api.claimDevice({ pairing_id: pairingId, device_id: effectiveId, name: name.trim(), color, interval_seconds: interval });
            setClaimedId(dev.device.id);
            setStep(4);
          }} />
      )}

      {step === 4 && claimedId && <VerifyStep deviceId={claimedId} onBack={() => setStep(3)} onDone={() => setStep(5)} />}

      {step === 5 && (
        <Section title="Situa el dispositiu al plànol">
          <p className="text-[14px] text-ink-soft">La instal·lació està completa. Ara pots situar el sensor al plànol, indicar l'altura i l'estança.</p>
          <Link to={`/dispositius?selected=${claimedId ?? ""}`} className="w-fit rounded-full bg-ink px-5 py-2.5 text-[14px] font-medium text-paper">Obre el dispositiu</Link>
        </Section>
      )}
    </div>
  );
}

function AppleHomeProvisioning({ onBack }: { onBack: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [customId, setCustomId] = useState<string | null>(null);
  const [interval, setInterval] = useState(3600);
  const [created, setCreated] = useState<{ device: Device; device_key: string } | null>(null);
  const id = customId ?? slugify(name);
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices, refetchInterval: created ? 5000 : false });
  const conditions = useQuery({ queryKey: ["conditions"], queryFn: api.conditions, enabled: Boolean(created), refetchInterval: 5000 });
  const create = useMutation({
    mutationFn: () => api.createDevice({
      id, name: name.trim(), device_type: "Apple Home", sensor_type: "HomeKit",
      has_humidity: true, expected_interval_seconds: interval,
    }),
    onSuccess: (res) => { setCreated(res); void qc.invalidateQueries({ queryKey: ["devices"] }); },
  });
  const existing = devices.data?.some(d => d.id === id);
  const valid = DEVICE_ID_RE.test(id) && name.trim() && Number.isInteger(interval) && interval >= 30 && interval <= 86400;
  const cond = conditions.data?.devices.find(c => c.device_id === created?.device.id);
  const verified = !!devices.data?.find(d => d.id === created?.device.id)?.last_seen_at;
  return (
    <div className="mx-auto grid max-w-[880px] gap-8 px-5 py-8 md:px-8">
      <header>
        <p className="text-[12px] uppercase tracking-[0.12em] text-ink-mute">Gestió · Nou dispositiu</p>
        <h1 className="mt-1 text-[26px] font-semibold tracking-[-0.02em]">Apple Home / HomePod</h1>
      </header>
      {!created ? (
        <Section title="Identifica el sensor" onBack={onBack}>
          <p className="text-[14px] text-ink-soft">El HomePod ha d'estar configurat a Casa. Mesural rebrà les lectures que li enviïs amb Dreceres.</p>
          <form className="grid gap-4 text-[13px]" onSubmit={e => { e.preventDefault(); if (valid && !existing) create.mutate(); }}>
            <label className="grid gap-1">Nom
              <input value={name} onChange={e => setName(e.target.value)} required maxLength={120} placeholder="HomePod sala" className="rounded-xl bg-paper-2 px-3 py-2.5" />
            </label>
            <label className="grid gap-1">Identificador
              <input value={id} onChange={e => setCustomId(e.target.value)} required pattern="[a-z0-9][a-z0-9-]{1,62}" className="rounded-xl bg-paper-2 px-3 py-2.5" />
            </label>
            <label className="grid gap-1">Interval esperat (s)
              <input type="number" value={interval} min={30} max={86400} step={1} required onChange={e => setInterval(Number(e.target.value))} className="rounded-xl bg-paper-2 px-3 py-2.5" />
              <span className="text-[12px] text-ink-mute">Només serveix per detectar lectures antigues. El ritme real el defineixes a Casa/Dreceres.</span>
            </label>
            {existing && <p role="alert" className="text-bad">Aquest identificador ja existeix.</p>}
            {create.isError && <p role="alert" className="text-bad">No s'ha pogut crear el sensor. Revisa l'identificador o torna-ho a provar.</p>}
            <button type="submit" disabled={!valid || existing || create.isPending} className="w-fit rounded-full bg-ink px-5 py-2.5 font-medium text-paper disabled:opacity-50">Crea i genera clau</button>
          </form>
        </Section>
      ) : (
        <>
          <Section title="Connecta Dreceres">
            <AppleHomeConnection deviceId={created.device.id} deviceKey={created.device_key} />
          </Section>
          <Section title="Verifica la primera lectura">
            {verified ? (
              <div role="status" className="grid gap-2 text-[14px]">
                <p className="font-medium text-good">Lectura autenticada rebuda.</p>
                <p>{cond?.temperature_c != null ? `${cond.temperature_c.toFixed(1)} °C` : "—"} · {cond?.humidity_pct != null ? `${cond.humidity_pct.toFixed(1)} %` : "—"}</p>
                <Link to={`/dispositius?selected=${created.device.id}`} className="w-fit rounded-full bg-ink px-5 py-2.5 text-paper">Obre el dispositiu</Link>
              </div>
            ) : <p role="status" className="text-[14px] text-ink-soft">Executa la drecera a l'iPhone. Esperant una lectura…</p>}
          </Section>
        </>
      )}
    </div>
  );
}

function Section({ title, children, onBack, onNext, nextDisabled, nextLabel = "Continua" }: {
  title: string; children: React.ReactNode; onBack?: () => void; onNext?: () => void; nextDisabled?: boolean; nextLabel?: string;
}) {
  return (
    <section className="grid gap-5 rounded-3xl bg-surface p-6" aria-labelledby="step-title">
      <h2 id="step-title" className="text-[18px] font-semibold">{title}</h2>
      {children}
      {(onBack || onNext) && (
        <div className="flex justify-between gap-3 pt-2">
          {onBack ? <button type="button" onClick={onBack} className="rounded-full border border-line px-4 py-2 text-[13px]">Enrere</button> : <span />}
          {onNext && <button type="button" onClick={onNext} disabled={nextDisabled} className="rounded-full bg-ink px-5 py-2 text-[13px] font-medium text-paper disabled:opacity-50">{nextLabel}</button>}
        </div>
      )}
    </section>
  );
}

function Wiring() {
  return (
    <figure className="rounded-2xl bg-paper-2 p-4">
      <svg viewBox="0 0 520 170" role="img" aria-label="Connexió del DHT22 a la placa ESP32: VCC a 3V3, DATA a GPIO4 amb resistència de 10 kΩ, GND a GND" className="w-full max-w-[520px]">
        <rect x="20" y="20" width="170" height="130" rx="10" fill="none" stroke="currentColor" strokeOpacity=".4" />
        <text x="105" y="14" textAnchor="middle" fontSize="12" fill="currentColor">ESP32</text>
        <text x="172" y="55" textAnchor="end" fontSize="11" fill="currentColor">3V3</text>
        <text x="172" y="95" textAnchor="end" fontSize="11" fill="currentColor">GPIO4</text>
        <text x="172" y="135" textAnchor="end" fontSize="11" fill="currentColor">GND</text>
        <rect x="340" y="30" width="90" height="110" rx="10" fill="none" stroke="currentColor" strokeOpacity=".4" />
        <text x="385" y="24" textAnchor="middle" fontSize="12" fill="currentColor">DHT22</text>
        <text x="348" y="60" fontSize="11" fill="currentColor">VCC</text>
        <text x="348" y="100" fontSize="11" fill="currentColor">DATA</text>
        <text x="348" y="130" fontSize="11" fill="currentColor">GND</text>
        <path d="M190 55 H340" stroke="currentColor" strokeWidth="2" fill="none" />
        <path d="M190 95 H250 V70 H340" stroke="currentColor" strokeWidth="2" fill="none" />
        <path d="M190 135 H340" stroke="currentColor" strokeWidth="2" fill="none" />
        <rect x="262" y="58" width="30" height="10" fill="currentColor" fillOpacity=".5" />
        <text x="277" y="50" textAnchor="middle" fontSize="10" fill="currentColor">10 kΩ</text>
        <text x="250" y="150" textAnchor="middle" fontSize="10" fill="currentColor">entre VCC i DATA</text>
      </svg>
      <figcaption className="mt-2 text-[13px] text-ink-soft">
        <strong>3V3</strong> → VCC del sensor · <strong>GPIO4</strong> → DATA (amb resistència de 10 kΩ entre VCC i DATA) · <strong>GND</strong> → GND.
      </figcaption>
    </figure>
  );
}

const OUTCOME_TEXT: Record<string, string> = {
  timeout: "No s'ha rebut el codi a temps. Reinicia la placa (desconnecta i torna a connectar el USB) i torna a provar.",
  cancelled: "Lectura cancel·lada.",
  unsupported: "Aquest navegador no pot llegir el port USB. Fes servir Chrome o Edge, o enganxa el codi manualment.",
  permission_denied: "No tens permís per accedir al port USB. Torna a intentar-ho i accepta l'accés al port de la placa.",
  port_busy: "El port està ocupat. Tanca la finestra d'instal·lació, el monitor sèrie o qualsevol altre programa, i torna a provar.",
  disconnected: "La placa s'ha desconnectat. Comprova el cable USB (ha de transmetre dades) i torna a provar.",
  error: "No s'ha pogut llegir el port sèrie.",
};

function LinkStep({ onBack, onPaired, onClaim, pairingId }: {
  onBack: () => void; onPaired: (id: string) => void; onClaim: () => Promise<void>; pairingId: string | null;
}) {
  const [error, setError] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [manual, setManual] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const serialSupported = serialApi() !== null;

  // Stop any read in progress when the wizard step is left: the port is closed by the reader itself.
  useEffect(() => () => abortRef.current?.abort(), []);

  async function readFromSerial() {
    setError(null);
    setReading(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const result = await readPairingCode(serialApi(), { timeoutMs: 60_000, signal: ctrl.signal });
    abortRef.current = null;
    setReading(false);
    if (result.status === "found") {
      setManual(result.pairingId);
      onPaired(result.pairingId);
    } else if (result.status !== "cancelled") {
      setError(OUTCOME_TEXT[result.status] ?? OUTCOME_TEXT.error!);
    }
  }

  const claim = useMutation({
    mutationFn: onClaim,
    onError: (e) => setError(claimMessage(e)),
  });

  return (
    <Section title="Vincula el dispositiu" onBack={onBack}>
      <ol className="grid gap-2 text-[14px] text-ink-soft">
        <li>1. Assegura't que la placa està connectada per USB, amb la Wi-Fi configurada.</li>
        <li>2. Prem «Llegeix el codi del dispositiu» i tria el port de la placa. Si el codi no apareix, prem el botó RESET de la placa.</li>
        <li>3. Quan aparegui el codi, prem «Vincula».</li>
      </ol>
      {serialSupported ? (
        <div className="flex flex-wrap gap-2">
          {!reading ? (
            <button type="button" onClick={readFromSerial} className="rounded-full border border-line px-4 py-2 text-[13px]">
              Llegeix el codi del dispositiu
            </button>
          ) : (
            <>
              <span role="status" className="self-center text-[13px] text-ink-soft">Esperant el codi… (fins a 60 s)</span>
              <button type="button" onClick={() => abortRef.current?.abort()} className="rounded-full border border-line px-4 py-2 text-[13px]">
                Cancel·la
              </button>
            </>
          )}
        </div>
      ) : (
        <p className="text-[13px] text-bad">{OUTCOME_TEXT.unsupported}</p>
      )}
      <label className="grid gap-1.5 text-[13px]">Codi de vinculació
        <input value={pairingId ?? manual} onChange={(e) => { setManual(e.target.value); onPaired(e.target.value.trim().toLowerCase()); }}
          placeholder="32 caràcters hexadecimals" className="num rounded-xl bg-paper-2 px-3 py-2.5 text-[13px]" />
      </label>
      {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
      <button type="button" onClick={() => claim.mutate()} disabled={!pairingId || !/^[0-9a-f]{32}$/.test(pairingId) || claim.isPending}
        className="w-fit rounded-full bg-ink px-5 py-2 text-[13px] font-medium text-paper disabled:opacity-50">Vincula</button>
    </Section>
  );
}

function claimMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) return "La placa encara no s'ha registrat al servidor. Comprova el Wi-Fi i torna-ho a provar en uns segons.";
    if (e.status === 410) return "El codi ha caducat (24 h). Reinicia la placa per generar-ne un de nou.";
    if (e.status === 409) return "El perfil de la placa no coincideix amb aquest dispositiu.";
    if (e.status === 422) return "Revisa el nom i l'identificador.";
  }
  return "No s'ha pogut vincular el dispositiu.";
}

function VerifyStep({ deviceId, onBack, onDone }: { deviceId: string; onBack: () => void; onDone: () => void }) {
  const qc = useQueryClient();
  const devices = useQuery({ queryKey: ["devices"], queryFn: api.devices, refetchInterval: 5000 });
  const conditions = useQuery({ queryKey: ["conditions"], queryFn: api.conditions, refetchInterval: 5000 });
  const device: Device | undefined = devices.data?.find((d) => d.id === deviceId);
  const cond = conditions.data?.devices.find((c) => c.device_id === deviceId);
  const verified = Boolean(device?.last_seen_at && cond?.measured_at);
  useEffect(() => { if (verified) void qc.invalidateQueries({ queryKey: ["devices"] }); }, [verified, qc]);
  return (
    <Section title="Esperant la primera lectura" onBack={onBack} onNext={onDone} nextDisabled={!verified} nextLabel="Continua">
      {!verified && <p className="text-[14px] text-ink-soft">El dispositiu s'està connectant. Això pot trigar un minut. No cal fer res més.</p>}
      {verified && <p role="status" className="text-[14px] font-medium text-good">Lectura autenticada rebuda. La instal·lació està completa.</p>}
      <dl className="grid grid-cols-2 gap-3 text-[13px]">
        <dt className="text-ink-mute">Temperatura</dt><dd className="num">{cond?.temperature_c != null ? `${cond.temperature_c.toFixed(1)} °C` : "—"}</dd>
        <dt className="text-ink-mute">Humitat</dt><dd className="num">{cond?.humidity_pct != null ? `${cond.humidity_pct.toFixed(1)} %` : "—"}</dd>
        <dt className="text-ink-mute">Versió del firmware</dt><dd className="num">{device?.firmware_version ?? "—"}</dd>
        <dt className="text-ink-mute">Última comunicació</dt><dd>{ago(device?.last_seen_at)}</dd>
      </dl>
      {verified && <p className="text-[13px] text-ink-soft">Ja pots desconnectar el cable USB de l'ordinador i alimentar la placa amb un carregador de 5 V.</p>}
    </Section>
  );
}

