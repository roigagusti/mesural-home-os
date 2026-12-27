import { expect, test, type Page } from "@playwright/test";

// Device provisioning wizard and OTA controls, in the browser.
//
// SIMULATED: the API is mocked with page.route, and the USB port is a stub of navigator.serial injected before the
// page loads. These tests check the UI and its error handling only. They do NOT validate that a real ESP32 pairs,
// flashes, reboots or updates over the air: that requires the physical-hardware procedure in docs/provisioning.md.

const CODE = "0123456789abcdef0123456789abcdef";
const PROFILE = {
  id: "esp32-dht22-gpio4", name: "ESP32 + DHT22", mcu: "ESP32", sensor: "DHT22", has_humidity: true,
  min_interval_seconds: 30, default_gpio: 4, firmware_built: true,
};
const RELEASE = {
  profile_id: "esp32-dht22-gpio4", version: "2.0.0", sha256: "a".repeat(64), size_bytes: 871776,
  changelog: "Primera versió", published_at: "2026-12-01T10:00:00", withdrawn: false, factory_available: true,
  factory_sha256: "b".repeat(64),
};
const RELEASE_2 = { ...RELEASE, version: "2.1.0", changelog: "Millores de OTA" };

type Scenario = "found" | "unsupported" | "denied" | "disconnected" | "busy" | "silent";

// Simulated USB port. The real browser API is not used here.
async function simulateUsb(page: Page, scenario: Scenario) {
  await page.addInitScript(({ scenario, code }) => {
    const enc = new TextEncoder();
    (window as unknown as { __usbCloses: number }).__usbCloses = 0;
    const makePort = () => ({
      readable: new ReadableStream<Uint8Array>({
        start(c) {
          if (scenario === "found") c.enqueue(enc.encode(`I (12) mesural: Mesural pairing code: ${code}\n`));
          if (scenario === "disconnected") setTimeout(() => c.error(new DOMException("device lost", "NetworkError")), 50);
        },
      }),
      async open() { if (scenario === "busy") throw new DOMException("in use", "InvalidStateError"); },
      async close() { (window as unknown as { __usbCloses: number }).__usbCloses += 1; },
    });
    const serial = {
      async requestPort() {
        if (scenario === "denied") throw new DOMException("denied", "NotAllowedError");
        return makePort();
      },
      addEventListener() {}, removeEventListener() {},
    };
    // Chromium has a native navigator.serial; "unsupported" shadows it so the page behaves like an old browser.
    Object.defineProperty(navigator, "serial", { value: scenario === "unsupported" ? undefined : serial, configurable: true });
  }, { scenario, code: CODE });
}

type Opts = {
  devices?: Array<Record<string, unknown>>;
  firmware?: typeof RELEASE[];
  claimStatus?: number;
};

// Mocked backend with mutable state, so a claim or an update changes what later reads return.
async function mockApi(page: Page, opts: Opts = {}) {
  const state = {
    devices: [...(opts.devices ?? [])] as Array<Record<string, unknown>>,
    claimBodies: [] as Array<Record<string, unknown>>,
    updateBodies: [] as Array<Record<string, unknown>>,
    deletes: 0,
    reading: false,
  };
  await page.route("**/api/**", (r) => r.fulfill({ status: 200, body: "[]", contentType: "application/json" }));
  await page.route("**/api/me", (r) => r.fulfill({ json: { authenticated: true, database: "demo" } }));
  await page.route("**/api/provisioning/profiles", (r) => r.fulfill({ json: [PROFILE] }));
  await page.route("**/api/firmware", (r) => r.fulfill({ json: opts.firmware ?? [RELEASE, RELEASE_2] }));
  await page.route("**/api/devices", (r) => {
    if (r.request().method() === "DELETE") state.deletes += 1;
    return r.fulfill({ json: state.devices });
  });
  await page.route("**/api/conditions", (r) => r.fulfill({
    json: { generated_at: new Date().toISOString(), devices: state.reading
      ? [{ device_id: "mesural-c", name: "Mesural C", room_id: null, status: "online", temperature_c: 21.4, humidity_pct: 47,
           measured_at: new Date().toISOString(), is_exterior: false, measurement_type: "ambient_interior" }]
      : [] },
  }));
  await page.route("**/api/provisioning/claim", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    state.claimBodies.push(body);
    if (opts.claimStatus && opts.claimStatus !== 201) {
      return r.fulfill({ status: opts.claimStatus, json: { detail: "error" } });
    }
    const dev = { id: body.device_id, name: body.name, firmware_version: null, last_seen_at: null, profile_id: PROFILE.id,
      enabled: true, color: "#0a84ff", device_type: "ESP32", sensor_type: "DHT22", room_id: null, measurement_type: "ambient_interior" };
    state.devices = [...state.devices.filter((d) => d.id !== dev.id), dev];
    return r.fulfill({ status: 201, json: { device: dev } });
  });
  await page.route("**/api/devices/*/update", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    state.updateBodies.push(body);
    state.devices = state.devices.map((d) => ({ ...d, target_firmware_version: body.version, update_state: "requested" }));
    return r.fulfill({ status: 202, json: state.devices[0] });
  });
  return state;
}

async function goThroughIdentify(page: Page, name = "Mesural C") {
  await page.goto("/dispositius/nou");
  await page.getByRole("button", { name: "Continua" }).click(); // step 1: requirements
  await page.getByLabel("Nom", { exact: true }).fill(name);
}

test.describe("wizard: device creation", () => {
  test("creates a device through the wizard and verifies the first authenticated reading", async ({ page }) => {
    await simulateUsb(page, "found");
    const state = await mockApi(page);
    await goThroughIdentify(page);
    await expect(page.getByLabel("Identificador")).toHaveValue("mesural-c");
    await page.getByRole("button", { name: "Continua" }).click(); // -> install
    await page.getByRole("button", { name: "Ja està instal·lat" }).click(); // -> link
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await expect(page.getByLabel("Codi de vinculació")).toHaveValue(CODE);
    await page.getByRole("button", { name: "Vincula" }).click();
    await expect(page.getByText("Esperant la primera lectura")).toBeVisible();
    expect(state.claimBodies[0]).toMatchObject({ pairing_id: CODE, device_id: "mesural-c", name: "Mesural C" });
    state.reading = true;
    state.devices = state.devices.map((d) => ({ ...d, last_seen_at: new Date().toISOString(), firmware_version: "2.0.0" }));
    await expect(page.getByRole("status").filter({ hasText: "Lectura autenticada rebuda" })).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: "Continua" }).click();
    await expect(page.getByRole("link", { name: "Obre el dispositiu" })).toBeVisible();
    // The USB port was released after reading (no lock left behind).
    expect(await page.evaluate(() => (window as unknown as { __usbCloses: number }).__usbCloses)).toBeGreaterThan(0);
  });

  test("validates the identifier and refuses invalid characters", async ({ page }) => {
    await simulateUsb(page, "found");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByLabel("Identificador").fill("A B");
    await expect(page.getByRole("alert")).toContainText("L'identificador ha de tenir");
    await expect(page.getByRole("button", { name: "Continua" })).toBeDisabled();
  });

  test("an existing identifier needs an explicit recovery confirmation", async ({ page }) => {
    await simulateUsb(page, "found");
    const state = await mockApi(page, { devices: [{ id: "mesural-c", name: "Mesural C antic", profile_id: PROFILE.id, firmware_version: "2.0.0" }] });
    await goThroughIdentify(page);
    await expect(page.getByRole("alert")).toContainText("Pots recuperar-lo");
    const next = page.getByRole("button", { name: "Continua" });
    await expect(next).toBeDisabled();
    await page.getByRole("checkbox", { name: /recuperar aquest dispositiu/ }).check();
    await expect(next).toBeEnabled();
    await next.click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await page.getByRole("button", { name: "Vincula" }).click();
    await expect.poll(() => state.claimBodies.length).toBe(1);
    // Recovery keeps the device: the claim targets its existing id, and nothing is deleted.
    expect(state.claimBodies[0]).toMatchObject({ device_id: "mesural-c" });
    expect(state.deletes).toBe(0);
  });

  test("returning to a previous step keeps the entered data", async ({ page }) => {
    await simulateUsb(page, "found");
    await mockApi(page);
    await goThroughIdentify(page, "Estudi");
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Enrere" }).click();
    await expect(page.getByLabel("Nom", { exact: true })).toHaveValue("Estudi");
  });
});

test.describe("wizard: firmware and pairing errors", () => {
  test("missing firmware release blocks installation with a clear message", async ({ page }) => {
    await simulateUsb(page, "found");
    await mockApi(page, { firmware: [] });
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await expect(page.getByText("No hi ha firmware autoritzat")).toBeVisible();
    await expect(page.getByRole("button", { name: "Ja està instal·lat" })).toBeDisabled();
  });

  test("a browser without Web Serial cannot read the pairing code and is told why", async ({ page }) => {
    await simulateUsb(page, "unsupported");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await expect(page.getByText("Aquest navegador no pot llegir el port USB")).toBeVisible();
    await expect(page.getByRole("button", { name: "Llegeix el codi del dispositiu" })).toHaveCount(0);
  });

  test("USB permission denied is reported and the manual code field remains", async ({ page }) => {
    await simulateUsb(page, "denied");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await expect(page.getByRole("alert")).toContainText("No tens permís");
    await expect(page.getByLabel("Codi de vinculació")).toBeEditable();
  });

  test("a port held by another program (installer still open) is reported as busy", async ({ page }) => {
    await simulateUsb(page, "busy");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await expect(page.getByRole("alert")).toContainText("El port està ocupat");
  });

  test("a disconnected USB cable is reported", async ({ page }) => {
    await simulateUsb(page, "disconnected");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await expect(page.getByRole("alert")).toContainText("s'ha desconnectat");
  });

  test("a read that never gets the code times out and can be retried", async ({ page }) => {
    await page.clock.install();
    await simulateUsb(page, "silent");
    await mockApi(page);
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Esperant el codi" })).toBeVisible();
    await page.clock.fastForward(61_000);
    await expect(page.getByRole("alert")).toContainText("No s'ha rebut el codi a temps");
    await expect(page.getByRole("button", { name: "Llegeix el codi del dispositiu" })).toBeVisible();
  });

  test("an expired pairing code is reported and the device must restart the setup", async ({ page }) => {
    await simulateUsb(page, "found");
    await mockApi(page, { claimStatus: 410 });
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await page.getByRole("button", { name: "Vincula" }).click();
    await expect(page.getByRole("alert")).toContainText("ha caducat");
  });

  test("an unknown pairing is reported without claiming anything", async ({ page }) => {
    await simulateUsb(page, "found");
    await mockApi(page, { claimStatus: 404 });
    await goThroughIdentify(page);
    await page.getByRole("button", { name: "Continua" }).click();
    await page.getByRole("button", { name: "Ja està instal·lat" }).click();
    await page.getByRole("button", { name: "Llegeix el codi del dispositiu" }).click();
    await page.getByRole("button", { name: "Vincula" }).click();
    await expect(page.getByRole("alert")).toContainText("encara no s'ha registrat");
  });
});

test.describe("device page: firmware and OTA", () => {
  const device = { id: "mesural-c", name: "Mesural C", profile_id: PROFILE.id, firmware_version: "2.0.0",
    target_firmware_version: null, update_state: null, room_id: null, enabled: true, color: "#0a84ff",
    device_type: "ESP32", sensor_type: "DHT22", measurement_type: "ambient_interior", expected_interval_seconds: 60,
    temperature_offset: 0, humidity_offset: 0, installation_notes: null, last_seen_at: null, active_credentials: 1 };

  test("requests an OTA update to an authorised version after confirmation", async ({ page }) => {
    page.on("dialog", (d) => d.accept());
    const state = await mockApi(page, { devices: [device] });
    await page.goto("/dispositius");
    await page.getByRole("button", { name: /Mesural C/ }).click();
    const update = page.getByRole("button", { name: "Actualitza per OTA" });
    await expect(update).toBeDisabled();
    await page.getByLabel("Versió").selectOption("2.1.0");
    await update.click();
    await expect(page.getByRole("status").filter({ hasText: "Actualització sol·licitada" })).toBeVisible();
    expect(state.updateBodies[0]).toEqual({ version: "2.1.0", confirm: true });
  });

  test("the OTA request is not sent when the user cancels the confirmation", async ({ page }) => {
    page.on("dialog", (d) => d.dismiss());
    const state = await mockApi(page, { devices: [device] });
    await page.goto("/dispositius");
    await page.getByRole("button", { name: /Mesural C/ }).click();
    await page.getByLabel("Versió").selectOption("2.1.0");
    await page.getByRole("button", { name: "Actualitza per OTA" }).click();
    expect(state.updateBodies).toHaveLength(0);
  });

  test("a failed update says the previous firmware still runs", async ({ page }) => {
    await mockApi(page, { devices: [{ ...device, target_firmware_version: "2.1.0", update_state: "failed", update_detail: "verification failed" }] });
    await page.goto("/dispositius");
    await page.getByRole("button", { name: /Mesural C/ }).click();
    await expect(page.getByRole("status").filter({ hasText: "manté la versió anterior" })).toBeVisible();
    // After a failure the operator can retry with another authorised version (cancel is offered only while active).
    await expect(page.getByRole("button", { name: "Actualitza per OTA" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Cancel·la l'actualització" })).toHaveCount(0);
  });

  test("the OTA control only offers released versions for this hardware profile", async ({ page }) => {
    await mockApi(page, { devices: [device], firmware: [RELEASE, RELEASE_2, { ...RELEASE_2, version: "2.2.0", withdrawn: true }] });
    await page.goto("/dispositius");
    await page.getByRole("button", { name: /Mesural C/ }).click();
    const select = page.getByLabel("Versió");
    // placeholder + 2.1.0; the installed 2.0.0 and the withdrawn 2.2.0 are not offered
    await expect(select.locator("option")).toHaveCount(2);
    await expect(select).toContainText("2.1.0");
    await expect(select).not.toContainText("2.2.0");
  });
});


test("Apple Home provisioning displays a private key, POST instructions and verifies a reading", async ({ page }) => {
  await mockApi(page);
  let device: Record<string, unknown> | null = null;
  let received = false;
  await page.route("**/api/devices", route => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON();
      expect(body.device_type).toBe("Apple Home");
      expect(body.id).toBe("homepod-sala");
      expect(body.expected_interval_seconds).toBe(3600);
      device = { ...body, profile_id: "apple-home", last_seen_at: null, enabled: true };
      return route.fulfill({ status: 201, json: { device, device_key: "test-key-not-a-real-credential" } });
    }
    return route.fulfill({ json: device ? [{ ...device, last_seen_at: received ? new Date().toISOString() : null }] : [] });
  });
  await page.route("**/api/conditions", route => route.fulfill({ json: { devices: received ? [
    { device_id: "homepod-sala", temperature_c: 19.5, humidity_pct: 63, measured_at: new Date().toISOString() }
  ] : [] } }));
  await page.goto("/dispositius/nou");
  await page.getByRole("button", { name: /Apple Home \/ HomePod/ }).click();
  await page.getByLabel("Nom", { exact: true }).fill("HomePod sala");
  await expect(page.getByLabel("Identificador")).toHaveValue("homepod-sala");
  await page.getByRole("button", { name: "Crea i genera clau" }).click();
  await expect(page.getByLabel("X-Device-Key", { exact: true })).toHaveValue("test-key-not-a-real-credential");
  await expect(page.getByLabel("URL d'enviament")).toHaveValue(/\/ingest\/homepod-sala$/);
  await expect(page.getByText("Esperant una lectura…", { exact: false })).toBeVisible();
  await expect(page.locator("esp-web-install-button")).toHaveCount(0);
  received = true;
  await expect(page.getByText("Lectura autenticada rebuda.", { exact: true })).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole("link", { name: "Obre el dispositiu" })).toHaveAttribute("href", "/dispositius?selected=homepod-sala");
});
