import { expect, test } from "@playwright/test";

// UI behaviour of the local login screen. Credentials and session rules are covered by backend tests.
// The API is mocked here so these tests never use a real password.

test.beforeEach(async ({ page }) => {
  await page.route("**/api/me", (r) => r.fulfill({ status: 200, body: '{"authenticated":false}', contentType: "application/json" }));
});

test("shows the login form without any Auth0 mention", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Mesural Home" })).toBeVisible();
  await expect(page.getByLabel("Usuari")).toBeVisible();
  await expect(page.locator('input[name="password"]')).toHaveAttribute("type", "password");
  await expect(page.locator("body")).not.toContainText(/auth0/i);
});

test("password can be shown and hidden", async ({ page }) => {
  await page.goto("/");
  const pwd = page.locator('input[name="password"]');
  await pwd.fill("some-password-value");
  await page.getByRole("button", { name: "Mostra la contrasenya" }).click();
  await expect(pwd).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Amaga la contrasenya" }).click();
  await expect(pwd).toHaveAttribute("type", "password");
});

test("wrong credentials show a generic error and keep the user on the login screen", async ({ page }) => {
  await page.route("**/api/login", (r) => r.fulfill({ status: 401, body: '{"detail":"Credencials incorrectes"}', contentType: "application/json" }));
  await page.goto("/");
  await page.getByLabel("Usuari").fill("owner");
  await page.locator('input[name="password"]').fill("definitely-wrong-1");
  await page.getByRole("button", { name: "Entra" }).click();
  await expect(page.getByRole("alert")).toHaveText("Usuari o contrasenya incorrectes.");
  await expect(page.getByRole("button", { name: "Entra" })).toBeVisible();
});

test("throttled login shows a retry message", async ({ page }) => {
  await page.route("**/api/login", (r) => r.fulfill({ status: 429, body: '{"detail":"too many"}', contentType: "application/json" }));
  await page.goto("/");
  await page.getByLabel("Usuari").fill("owner");
  await page.locator('input[name="password"]').fill("whatever-password");
  await page.getByRole("button", { name: "Entra" }).click();
  await expect(page.getByRole("alert")).toContainText("Massa intents");
});

test("a successful login reloads the app session", async ({ page }) => {
  let authenticated = false;
  await page.unroute("**/api/me");
  await page.route("**/api/me", (r) => r.fulfill({ status: 200, body: JSON.stringify({ authenticated, database: authenticated ? "demo" : null }), contentType: "application/json" }));
  await page.route("**/api/login", (r) => { authenticated = true; return r.fulfill({ status: 204, body: "" }); });
  await page.route("**/api/summary", (r) => r.fulfill({ status: 200, body: JSON.stringify({ interior_mean_c: null, interior_mean_humidity_pct: null, exterior_c: null, coldest_device: null, devices_online: 0, devices_total: 0, generated_at: new Date().toISOString() }), contentType: "application/json" }));
  await page.goto("/");
  await page.getByLabel("Usuari").fill("owner");
  await page.locator('input[name="password"]').fill("a-test-only-password");
  await page.getByRole("button", { name: "Entra" }).click();
  await expect(page.getByRole("button", { name: "Tanca la sessió" })).toBeVisible();
});

test("the submit button stays disabled until both fields are filled", async ({ page }) => {
  await page.goto("/");
  const button = page.getByRole("button", { name: "Entra" });
  await expect(button).toBeDisabled();
  await page.getByLabel("Usuari").fill("owner");
  await expect(button).toBeDisabled();
  await page.locator('input[name="password"]').fill("x");
  await expect(button).toBeEnabled();
});
