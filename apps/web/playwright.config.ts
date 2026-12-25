import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 90_000,
  expect: { timeout: 10_000 },
  workers: 4,
  fullyParallel: false,
  reporter: [["list"]],
  use: { locale: "es-CO", timezoneId: "America/Bogota", viewport: { width: 1280, height: 860 }, screenshot: "only-on-failure", actionTimeout: 10_000 },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }, { name: "webkit", use: { browserName: "webkit" }, testMatch: /humo|telefono/ }],
});
