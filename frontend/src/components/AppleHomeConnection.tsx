import { useState } from "react";

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="grid gap-1">
      <label className="text-[12px] font-medium text-ink-soft">{label}</label>
      <div className="flex items-center gap-2">
        <input aria-label={label} readOnly value={value} onFocus={e => e.currentTarget.select()}
          className="num min-w-0 flex-1 select-all rounded-md bg-paper px-2 py-2 text-[12px]" />
        <button type="button" className="rounded-full border border-line px-3 py-1.5 text-[12px]"
          onClick={async () => { try { await navigator.clipboard.writeText(value); setCopied(true); } catch { setCopied(false); } }}>
          {copied ? "Copiat" : "Copia"}
        </button>
      </div>
    </div>
  );
}

export function AppleHomeConnection({ deviceId, deviceKey }: { deviceId: string; deviceKey?: string }) {
  const url = `${window.location.origin}/ingest/${encodeURIComponent(deviceId)}`;
  return (
    <div className="grid gap-4 text-[13px]">
      <p className="text-ink-soft">A Dreceres, obtén l'estat de temperatura i humitat del sensor de Casa.
        Si cal, converteix la temperatura a graus Celsius i extreu els números. La humitat ha de ser un percentatge de 0 a 100.</p>
      <CopyField label="URL d'enviament" value={url} />
      {deviceKey && (
        <div className="grid gap-2 rounded-xl border border-warn/40 bg-warn/10 p-3">
          <CopyField label="X-Device-Key" value={deviceKey} />
          <p className="text-[12px]">Clau privada: copia-la ara a Dreceres. No es tornarà a mostrar. No comparteixis la drecera amb la clau inclosa.</p>
        </div>
      )}
      <ol className="grid gap-2 text-ink-soft">
        <li>1. Afegeix l'acció «Obtenir contingut de l'URL» amb l'URL anterior.</li>
        <li>2. Tria el mètode <strong>POST</strong>.</li>
        <li>3. A Capçaleres, afegeix <code>Content-Type: application/json</code> i <code>X-Device-Key</code> amb la clau privada.</li>
        <li>4. A Cos de la petició, tria JSON. Afegeix els camps numèrics <code>t</code> (temperatura en °C) i <code>h</code> (humitat en %) amb les variables de Dreceres.</li>
      </ol>
      <pre className="rounded-lg bg-paper-2 p-3 text-[12px]">{'{ "t": 19.5, "h": 63 }'}</pre>
      <p>Executa-la una vegada. HTTP 204 (sense contingut) indica que s'ha acceptat. Després programa una automatització de Casa, convertida a drecera, a les hores de lectura que vulguis. Prova que funciona des de la central domòtica amb el telèfon bloquejat.</p>
    </div>
  );
}
