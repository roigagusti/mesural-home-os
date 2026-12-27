// Reads the pairing code the device prints on every boot ("Mesural pairing code: <32 hex>").
//
// Guarantees, whatever happens on the port:
// - the whole read is bounded by a timeout, including a read() that is waiting for data (the reader is cancelled);
// - the caller can cancel with an AbortSignal;
// - the reader lock is released and the port is closed on every exit path;
// - a disconnected cable or a port held by another program is reported as a distinct outcome;
// - the buffer is capped, so a chatty device cannot grow memory without bound.
// The Web Serial API is passed in, so the logic is unit-tested with a fake port and E2E-tested with a simulated one.

export const PAIRING_RE = /Mesural pairing code:\s*([0-9a-f]{32})/i;
export const MAX_BUFFER_CHARS = 8192;
export const DEFAULT_TIMEOUT_MS = 60_000;

export type PairingReadOutcome =
  | { status: "found"; pairingId: string }
  | { status: "timeout" }
  | { status: "cancelled" }
  | { status: "unsupported" }
  | { status: "permission_denied" }
  | { status: "port_busy" }
  | { status: "disconnected" }
  | { status: "error" };

export type SerialPortLike = {
  readable: ReadableStream<Uint8Array> | null;
  open(options: { baudRate: number }): Promise<void>;
  close(): Promise<void>;
};

export type SerialLike = {
  requestPort(): Promise<SerialPortLike>;
  addEventListener?(type: "disconnect", listener: (ev: { target: unknown }) => void): void;
  removeEventListener?(type: "disconnect", listener: (ev: { target: unknown }) => void): void;
};

export function serialApi(nav: unknown = typeof navigator === "undefined" ? undefined : navigator): SerialLike | null {
  const serial = (nav as { serial?: SerialLike } | undefined)?.serial;
  return serial ?? null;
}

// Pure: extracts the code from a buffer that may hold partial lines.
export function findPairingCode(buffer: string): string | null {
  const m = buffer.match(PAIRING_RE);
  return m ? m[1]!.toLowerCase() : null;
}

export async function readPairingCode(
  serial: SerialLike | null,
  opts: { timeoutMs?: number; signal?: AbortSignal; baudRate?: number } = {},
): Promise<PairingReadOutcome> {
  if (!serial) return { status: "unsupported" };
  const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const baudRate = opts.baudRate ?? 115200;

  let port: SerialPortLike;
  try {
    port = await serial.requestPort();
  } catch (e) {
    const name = (e as { name?: string })?.name;
    if (name === "NotFoundError" || name === "AbortError") return { status: "cancelled" };
    if (name === "SecurityError" || name === "NotAllowedError") return { status: "permission_denied" };
    return { status: "error" };
  }

  if (opts.signal?.aborted) return { status: "cancelled" };

  try {
    await port.open({ baudRate });
  } catch (e) {
    // Typically: the port is already open in the ESP Web Tools dialog or another program.
    const name = (e as { name?: string })?.name;
    return { status: name === "InvalidStateError" || name === "NetworkError" ? "port_busy" : "error", };
  }

  let reader: ReadableStreamDefaultReader<string> | null = null;
  let outcome: PairingReadOutcome | null = null;
  const finish = (o: PairingReadOutcome) => { if (outcome === null) outcome = o; };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const onAbort = () => { finish({ status: "cancelled" }); void reader?.cancel().catch(() => undefined); };
  const onDisconnect = (ev: { target: unknown }) => {
    if (ev.target === port) { finish({ status: "disconnected" }); void reader?.cancel().catch(() => undefined); }
  };

  try {
    if (!port.readable) return { status: "error" };
    reader = port.readable.pipeThrough(new TextDecoderStream()).getReader();
    timer = setTimeout(() => { finish({ status: "timeout" }); void reader?.cancel().catch(() => undefined); }, timeoutMs);
    opts.signal?.addEventListener("abort", onAbort);
    serial.addEventListener?.("disconnect", onDisconnect);

    let buffer = "";
    while (outcome === null) {
      const { value, done } = await reader.read();
      if (done) { finish({ status: "disconnected" }); break; }
      buffer += value ?? "";
      const code = findPairingCode(buffer);
      if (code) { finish({ status: "found", pairingId: code }); break; }
      if (buffer.length > MAX_BUFFER_CHARS) buffer = buffer.slice(-MAX_BUFFER_CHARS);
    }
  } catch {
    finish({ status: "disconnected" }); // a read that fails mid-way means the device went away
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onAbort);
    serial.removeEventListener?.("disconnect", onDisconnect);
    if (reader) {
      try { await reader.cancel(); } catch { /* already closed */ }
      try { reader.releaseLock(); } catch { /* already released */ }
    }
    try { await port.close(); } catch { /* the cable may already be gone */ }
  }
  return outcome ?? { status: "error" };
}
