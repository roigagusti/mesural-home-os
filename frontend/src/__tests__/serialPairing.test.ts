import { describe, expect, it } from "vitest";
import { findPairingCode, readPairingCode, type SerialLike, type SerialPortLike } from "../lib/serialPairing";

const CODE = "0123456789abcdef0123456789abcdef";

// Simulated USB port (test-only). Lines are queued by the test; a stream that never delivers simulates silence.
function fakePort(opts: { lines?: string[]; silent?: boolean; openError?: string; readError?: boolean } = {}) {
  const state = { closed: false, cancelled: false, released: false };
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const enc = new TextEncoder();
  const port: SerialPortLike & { state: typeof state } = {
    state,
    readable: new ReadableStream<Uint8Array>({
      start(c) {
        controller = c;
        if (!opts.silent) for (const l of opts.lines ?? []) c.enqueue(enc.encode(l));
        if (opts.readError) c.error(new DOMException("device lost", "NetworkError"));
      },
      cancel() { state.cancelled = true; },
    }),
    async open() { if (opts.openError) throw new DOMException("busy", opts.openError); },
    async close() { state.closed = true; },
  };
  return { port, push: (t: string) => controller.enqueue(new TextEncoder().encode(t)) };
}

function fakeSerial(port: SerialPortLike, requestError?: string): SerialLike & { fire(): void } {
  const listeners: Array<(ev: { target: unknown }) => void> = [];
  return {
    async requestPort() { if (requestError) throw new DOMException("x", requestError); return port; },
    addEventListener(_t, l) { listeners.push(l); },
    removeEventListener(_t, l) { listeners.splice(listeners.indexOf(l), 1); },
    fire() { listeners.forEach((l) => l({ target: port })); },
  };
}

describe("findPairingCode", () => {
  it("finds the code in a log line and ignores other text", () => {
    expect(findPairingCode(`I (1) mesural: Mesural pairing code: ${CODE}\n`)).toBe(CODE);
    expect(findPairingCode("no code here")).toBeNull();
  });
});

describe("readPairingCode", () => {
  it("returns the code and closes the port", async () => {
    const { port } = fakePort({ lines: ["boot...\n", `I mesural: Mesural pairing code: ${CODE}\n`] });
    const r = await readPairingCode(fakeSerial(port), { timeoutMs: 2000 });
    expect(r).toEqual({ status: "found", pairingId: CODE });
    expect(port.state.cancelled).toBe(true);
    expect(port.state.closed).toBe(true);
  });

  it("enforces the timeout even while read() is waiting for data", async () => {
    const { port } = fakePort({ silent: true });
    const started = Date.now();
    const r = await readPairingCode(fakeSerial(port), { timeoutMs: 80 });
    expect(r).toEqual({ status: "timeout" });
    expect(Date.now() - started).toBeLessThan(1500);
    expect(port.state.closed).toBe(true);
  });

  it("supports cancellation while waiting", async () => {
    const { port } = fakePort({ silent: true });
    const ctrl = new AbortController();
    const pending = readPairingCode(fakeSerial(port), { timeoutMs: 5000, signal: ctrl.signal });
    setTimeout(() => ctrl.abort(), 20);
    expect(await pending).toEqual({ status: "cancelled" });
    expect(port.state.closed).toBe(true);
  });

  it("reports a disconnected cable and still releases the port", async () => {
    const { port } = fakePort({ readError: true });
    const r = await readPairingCode(fakeSerial(port), { timeoutMs: 2000 });
    expect(r.status).toBe("disconnected");
    expect(port.state.closed).toBe(true);
  });

  it("reports a disconnect event from the browser", async () => {
    const { port } = fakePort({ silent: true });
    const serial = fakeSerial(port);
    const pending = readPairingCode(serial, { timeoutMs: 2000 });
    setTimeout(() => serial.fire(), 20);
    expect((await pending).status).toBe("disconnected");
    expect(port.state.closed).toBe(true);
  });

  it("reports a port held by another program without leaving it locked", async () => {
    const { port } = fakePort({ openError: "InvalidStateError" });
    expect(await readPairingCode(fakeSerial(port))).toEqual({ status: "port_busy" });
  });

  it("maps permission and chooser outcomes", async () => {
    const { port } = fakePort();
    expect(await readPairingCode(fakeSerial(port, "NotAllowedError"))).toEqual({ status: "permission_denied" });
    expect(await readPairingCode(fakeSerial(port, "NotFoundError"))).toEqual({ status: "cancelled" });
  });

  it("reports unsupported browsers without touching a port", async () => {
    expect(await readPairingCode(null)).toEqual({ status: "unsupported" });
  });

  it("bounds the buffer when the device prints a lot before the code", async () => {
    const noise = "x".repeat(20_000);
    const { port } = fakePort({ lines: [noise, `Mesural pairing code: ${CODE}\n`] });
    expect(await readPairingCode(fakeSerial(port), { timeoutMs: 2000 })).toEqual({ status: "found", pairingId: CODE });
  });
});
