import { test, expect, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

const OUT = process.env.SHOTS_DIR ?? "../docs/screenshots";
mkdirSync(OUT, { recursive: true });

async function open(page: Page, path: string, theme: "light" | "dark") {
  await page.addInitScript((t) => localStorage.setItem("mesural-theme", t), theme);
  await page.goto(path);
}

for (const theme of ["light", "dark"] as const) {
  test(`screens ${theme}`, async ({ page }, info) => {
    const tag = `${info.project.name}-${theme}`;
    await open(page, "/", theme);
    await expect(page.getByRole("img", { name: "Plànol de l'habitatge" })).toBeVisible();
    await page.waitForTimeout(900);
    await page.screenshot({ path: `${OUT}/01-home-${tag}.png`, fullPage: true });

    await page.getByRole("tab", { name: "Humitat" }).click();
    await page.waitForTimeout(700);
    await page.screenshot({ path: `${OUT}/02-humidity-${tag}.png`, fullPage: true });
    await page.getByRole("tab", { name: "Temperatura" }).click();

    await page.getByRole("button", { name: /^Dormitori central: / }).click();
    await page.waitForTimeout(700);
    await page.screenshot({ path: `${OUT}/03-selected-sensor-${tag}.png`, fullPage: true });

    await page.getByRole("button", { name: "Cuina", exact: true }).focus();
    await page.keyboard.press("Enter");
    await page.waitForTimeout(700);
    await page.screenshot({ path: `${OUT}/04-selected-room-${tag}.png`, fullPage: true });

    await page.getByRole("button", { name: "Reprodueix" }).click();
    await page.waitForTimeout(1200);
    await page.getByRole("button", { name: "Pausa" }).click();
    await page.screenshot({ path: `${OUT}/05-playback-${tag}.png`, fullPage: true });

    await page.goto("/analitica");
    await page.waitForTimeout(900);
    await page.screenshot({ path: `${OUT}/06-analytics-${tag}.png`, fullPage: true });

    await page.goto("/dispositius");
    await page.waitForTimeout(900);
    await page.screenshot({ path: `${OUT}/07-devices-${tag}.png`, fullPage: true });
    await page.getByRole("link", { name: "Nou dispositiu" }).click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${OUT}/08-device-create-${tag}.png`, fullPage: true });
  });
}

test("empty, offline and error states (mocked API)", async ({ page }, info) => {
  if (info.project.name !== "desktop-1440") test.skip();
  await page.route("**/api/summary", (r) => r.fulfill({ status: 500, body: '{"detail":"error"}', contentType: "application/json" }));
  await page.route("**/api/snapshot*", (r) => r.fulfill({ json: { at: new Date().toISOString(), devices: [] } }));
  await page.route("**/api/devices", (r) => r.fulfill({ json: [] }));
  await open(page, "/", "light");
  await expect(page.getByRole("img", { name: "Plànol de l'habitatge" })).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/09-empty-state-desktop-light.png`, fullPage: true });
  await page.goto("/dispositius");
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${OUT}/10-empty-devices-desktop-light.png`, fullPage: true });
});

test("login screen when not authenticated", async ({ page }, info) => {
  if (info.project.name !== "desktop-1440") test.skip();
  await page.route("**/api/me", (r) => r.fulfill({ status: 200, body: '{"authenticated":false}', contentType: "application/json" }));
  await open(page, "/", "light");
  await expect(page.getByRole("button", { name: "Entra" })).toBeVisible();
  await page.screenshot({ path: `${OUT}/11-login-gate.png` });
});
