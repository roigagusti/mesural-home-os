import { test, expect } from "@playwright/test";

test("configured plan is editable and creates a room in the private database", async ({ page }, info) => {
  // A separate fictional corner polygon per run; no edit to existing sensor positions.
  const name = `Test room ${info.project.name} ${Date.now()}`;
  await page.goto("/configuracio");
  await expect(page.getByRole("heading", { name: "Configuració de l'habitatge" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Plànol per dibuixar estances" })).toBeVisible();
  await page.getByLabel("Nom", { exact: true }).fill(name);
  const editor = page.getByRole("img", { name: "Editor gràfic de polígons" });
  await editor.scrollIntoViewIfNeeded();
  const box = (await editor.boundingBox())!;
  for (const [x, y] of [[0.01, 0.01], [0.04, 0.01], [0.04, 0.05], [0.01, 0.05]]) {
    await editor.click({ position: { x: box.width * x!, y: box.height * y! } });
  }
  await page.getByRole("button", { name: "Desa l'estança" }).click();
  await expect(page.getByLabel("Selecciona una estança")).not.toHaveValue("");
  await expect(page.getByLabel("Nom", { exact: true })).toHaveValue(name);
  await page.reload();
  await expect(page.getByRole("option", { name })).toHaveCount(1);
});
