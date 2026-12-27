import { test, expect, type Page } from "@playwright/test";

async function open(page: Page) {
  await page.addInitScript(() => localStorage.setItem("mesural-theme", "light"));
  await page.goto("/");
  await expect(page.getByRole("img", { name: "Plànol de l'habitatge" })).toBeVisible();
}

const stage = (page: Page) => page.locator("[data-stage]");
const scaleOf = async (page: Page) =>
  Number((await stage(page).evaluate((el) => getComputedStyle(el).transform)).match(/matrix\(([^,]+)/)?.[1] ?? 1);

test("zoom in, pan state and reset-view controls", async ({ page }) => {
  await open(page);
  expect(await scaleOf(page)).toBeCloseTo(1, 2);
  await page.getByRole("button", { name: "Allunya", exact: true }).click();
  await expect.poll(() => scaleOf(page)).toBeGreaterThan(1.2);
  await page.getByRole("button", { name: "Restaura la vista" }).click();
  await expect.poll(() => scaleOf(page)).toBeCloseTo(1, 2);
});

test("plan occupies about 85% of the drawing area and stays centred", async ({ page }) => {
  await open(page);
  // Check against the actual image, not the dimensions of any particular home.
  const aspect = await page.getByRole("img", { name: "Plànol de l'habitatge" }).evaluate(async (el) => {
    const img = el as HTMLImageElement;
    await img.decode();
    return img.naturalHeight / img.naturalWidth;
  });
  expect(aspect).toBeGreaterThan(0);
  const frame = await page.locator(".floor-plan").boundingBox();
  const s = await stage(page).boundingBox();
  expect(frame && s).toBeTruthy();
  // Fit inside 85% of the drawing area in both directions: the limiting side reaches 85%.
  const share = Math.max(s!.width / frame!.width, s!.height / frame!.height);
  expect(share).toBeGreaterThan(0.8);
  expect(share).toBeLessThan(0.9);
  expect(Math.abs(s!.x + s!.width / 2 - (frame!.x + frame!.width / 2))).toBeLessThan(2);
  expect(s!.height / s!.width).toBeCloseTo(aspect, 2); // aspect preserved
});

test("sensor height can be edited in metres with centimetre precision", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: /^Cuina: / }).click();
  const height = page.getByLabel("Alçada en metres");
  await height.fill("1.08");
  await page.getByRole("button", { name: "Desa", exact: true }).first().click();
  await expect(page.getByText("1.08 m").first()).toBeVisible();
});

test("drag a sensor on the plan with the mouse, save, and keep the placement history", async ({ page, request }) => {
  await open(page);
  const before = await (await request.get("/api/devices/demo-cuina/placements")).json();
  await page.getByRole("button", { name: /^Cuina: / }).click();
  await page.getByRole("button", { name: "Edita al plànol" }).click();
  const marker = page.getByRole("button", { name: /^Cuina: / });
  await marker.scrollIntoViewIfNeeded();
  const box = await marker.boundingBox();
  const plan = await stage(page).boundingBox();
  expect(box && plan).toBeTruthy();
  // Drag towards the plan centre by a fraction of the distance. A fixed pixel offset would walk the sensor into
  // the plan edge across repeated runs on the same database, where clamping makes the move a no-op.
  const from = { x: box!.x + box!.width / 2, y: box!.y + box!.height / 2 };
  const centre = { x: plan!.x + plan!.width / 2, y: plan!.y + plan!.height / 2 };
  const to = { x: from.x + 0.2 * (centre.x - from.x), y: from.y + 0.2 * (centre.y - from.y) };
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 8 });
  await page.mouse.up();
  const bar = page.getByRole("status");
  await expect(bar.getByText(/x \d\.\d{4} · y \d\.\d{4}/)).toBeVisible();
  await bar.getByRole("button", { name: "Desa", exact: true }).click();
  await expect(bar).toHaveCount(0);
  await expect.poll(async () => (await (await request.get("/api/devices/demo-cuina/placements")).json()).length)
    .toBeGreaterThan(before.length);
  const after = await (await request.get("/api/devices/demo-cuina/placements")).json();
  const closed = after.find((p: { valid_to: string | null }) => p.valid_to);
  expect(closed).toBeTruthy(); // previous interval closed, not rewritten
});

test("moving a sensor with the keyboard nudges the draft precisely", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: /^Dormitori central: / }).click();
  await page.getByRole("button", { name: "Edita al plànol" }).click();
  const readout = page.getByRole("status").getByText(/x \d\.\d{4} · y \d\.\d{4}/);
  const before = await readout.textContent();
  await page.getByRole("button", { name: /^Dormitori central: / }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(readout).not.toHaveText(before ?? "");
  await page.getByRole("status").getByRole("button", { name: "Cancel·la", exact: true }).click();
});

// The fictional kitchen is a rectangle. Its lower-right corner is clear of the
// sensor marker, including after the drag test moves the marker towards the centre.
// Exercise a real pointer/touch hit on the room, not a forced click or keyboard fallback.
async function kitchenTarget(page: Page) {
  const room = page.getByRole("button", { name: "Cuina", exact: true });
  await room.scrollIntoViewIfNeeded();
  const box = await room.boundingBox();
  expect(box).toBeTruthy();
  return { room, position: { x: box!.width * 0.88, y: box!.height * 0.90 } };
}

test("room panel shows area status, ceiling and volume rules", async ({ page, request }) => {
  await open(page);
  const { room: kitchen, position } = await kitchenTarget(page);
  await kitchen.click({ position });
  await expect(page.getByRole("heading", { name: "Cuina", exact: true })).toBeVisible();
  await expect(page.getByText("Volum interior")).toBeVisible();
  await expect(page.getByText("No disponible").first()).toBeVisible(); // no scale configured: never invented
  const room = await (await request.get("/api/rooms")).json();
  const cuina = room.find((r: { id: string }) => r.id === "cuina");
  expect(cuina.volume_m3).toBeNull();
});

test("touch: tap a room on a phone-sized viewport", async ({ browser }, testInfo) => {
  test.skip(testInfo.project.name !== "mobile-390", "touch tap is verified on the phone project only");
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const page = await ctx.newPage();
  await open(page);
  const { room: kitchen, position } = await kitchenTarget(page);
  await kitchen.tap({ position });
  await expect(page.getByRole("heading", { name: "Cuina", exact: true })).toBeVisible();
  await expect(page.getByText("Volum interior")).toBeVisible();
  await ctx.close();
});
