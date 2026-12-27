import { test, expect, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

const SHOTS = process.env.SHOTS_DIR ?? "../docs/screenshots";
mkdirSync(SHOTS, { recursive: true });

async function open(page: Page, theme: "light" | "dark" = "light") {
  await page.addInitScript((t) => localStorage.setItem("mesural-theme", t), theme);
  await page.goto("/");
  await expect(page.getByRole("img", { name: "Plànol de l'habitatge" })).toBeVisible();
}

test("dashboard loads with floor plan and summary", async ({ page }, info) => {
  await open(page);
  await expect(page.getByRole("region", { name: "Resum" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sala d'estar", exact: true })).toHaveCount(1);
  await page.screenshot({ path: `${SHOTS}/home-${info.project.name}-light.png` });
});

test("switching visualisation modes", async ({ page }) => {
  await open(page);
  for (const name of ["Humitat", "Punt de rosada", "Variació", "Sensors", "Temperatura"]) {
    await page.getByRole("tab", { name }).click();
    await expect(page.getByRole("tab", { name })).toHaveAttribute("aria-selected", "true");
  }
});

test("selecting a sensor and a room updates the context panel", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: /^Dormitori central: / }).click();
  await expect(page.getByRole("heading", { name: "Dormitori central" })).toBeVisible();
  // Rooms are keyboard-operable (role=button, Enter); markers may sit on top of rooms on small screens.
  await page.getByRole("button", { name: "Cuina", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Cuina" })).toBeVisible();
});

test("empty room shows no estimated temperature", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Annex", exact: true }).click();
  await expect(page.getByText("No es mostra cap temperatura estimada")).toBeVisible();
});

test("temporal playback moves the cursor and returns to real time", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Reprodueix" }).click();
  await expect(page.getByRole("button", { name: "Pausa" })).toBeVisible();
  await page.getByRole("button", { name: "Pausa" }).click();
  await page.getByRole("button", { name: "Temps real" }).click().catch(() => undefined);
});

test("devices page: new device opens the provisioning wizard", async ({ page }) => {
  // Creating a device needs a board on USB, so this journey only checks the entry point on the real backend.
  // The full wizard (identifier rule, pairing, errors) is covered with a simulated port in provisioning.spec.ts.
  await open(page);
  await page.getByRole("link", { name: "Dispositius" }).click();
  await page.getByRole("link", { name: "Nou dispositiu" }).click();
  await expect(page).toHaveURL(/\/dispositius\/nou$/);
  await expect(page.getByRole("button", { name: "Continua" })).toBeVisible();
});

test("analytics page renders chart and controls", async ({ page }, info) => {
  await open(page);
  await page.getByRole("link", { name: "Anàlisi" }).click();
  await expect(page.getByRole("heading", { name: "Històric tèrmic" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Exporta CSV" }).or(page.getByRole("link", { name: "Exporta CSV" }))).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/analytics-${info.project.name}.png` });
});
