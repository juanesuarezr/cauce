import { AxeBuilder } from "@axe-core/playwright";
import { test as base, expect, type Page } from "@playwright/test";
import { spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "../../..");
const python = process.env["CAUCE_PYTHON"] ?? join(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

/** The real program in its own process with its own data folder, exactly as a person runs it. */
export class App {
  url = "";
  folder = mkdtempSync(join(tmpdir(), "cauce-e2e-"));
  #child?: ChildProcess;
  async start() {
    const packaged = process.env["CAUCE_APP"];
    const [cmd, args] = packaged ? [packaged, ["--sin-ventana"]] : [python, [join(root, "apps/desktop/cauce_desktop.py"), "--sin-ventana"]];
    const child = spawn(cmd, args, { env: { ...process.env, CAUCE_DATA_DIR: this.folder, PYTHONUNBUFFERED: "1" } });
    this.#child = child;
    let errors = "";
    child.stderr.on("data", (d) => (errors += d));
    this.url = await new Promise((ok, bad) => {
      child.stdout.on("data", (d) => ok(String(d).trim()));
      child.on("exit", (c) => bad(new Error(`El programa terminó con ${c}: ${errors}`)));
    });
  }
  get origin() { return new URL(this.url).origin; }
  async stop() {
    const child = this.#child!;
    if (child.exitCode !== null) return;
    child.removeAllListeners("exit");
    await new Promise((ok) => { child.once("exit", ok); child.kill("SIGTERM"); });
  }
}

export const PASSWORD = "agua clara de montaña";
export const test = base.extend<{ app: App; problems: string[] }>({
  app: async ({}, use) => { // eslint-disable-line no-empty-pattern
    const app = new App();
    await app.start();
    await use(app);
    await app.stop();
    rmSync(app.folder, { recursive: true, force: true });
  },
  /** Any script error or request outside this computer fails the test. */
  problems: [async ({ page }, use) => {
    const found: string[] = [];
    page.on("pageerror", (e) => found.push(e.message));
    page.on("request", (r) => { if (!/^(http:\/\/127\.0\.0\.1|blob:|data:)/.test(r.url())) found.push(`Salió a ${r.url()}`); });
    await use(found);
    expect(found).toEqual([]);
  }, { auto: true }],
});
export { expect };

export async function enter(page: Page, app: App) {
  await page.goto(app.url);
  await page.getByLabel("¿Cómo te llamas?").fill("Ana Prueba");
  await page.getByLabel("Usuario para entrar").fill("ana");
  await page.getByLabel("Contraseña").fill(PASSWORD);
  await page.locator("form .btn.primary").click();
  await page.getByLabel(/Lo guardé en un lugar seguro/).check();
  await page.getByRole("button", { name: "Continuar" }).click();
}
export async function practice(page: Page, app: App) {
  await enter(page, app);
  await page.getByRole("button", { name: /Practicar con un ejemplo/ }).click();
  await expect(page.locator(".practice")).toBeVisible({ timeout: 30_000 });
}
export async function as(page: Page, name: RegExp) {
  const list = page.getByLabel("Ver como");
  const label = await list.locator("option").filter({ hasText: name }).first().textContent();
  if ((await list.locator("option:checked").textContent()) === label) return;
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/persona") && r.ok()), list.selectOption({ label: label! })]);
  await expect(page.locator(".shell")).toBeVisible();
  await page.waitForLoadState("networkidle");
}
export async function noBarriers(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]!.target}`)).toEqual([]);
}
