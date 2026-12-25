import type { Page } from "@playwright/test";
import { as, expect, noBarriers, practice, test, type App } from "./app";

async function statement(page: Page, app: App, sample: RegExp) {
  await page.goto(app.origin + "/dinero/bancos");
  await page.getByRole("button", { name: "Subir extracto" }).click();
  await page.getByLabel("¿De cuál cuenta es?").fill("principal");
  await page.getByRole("option", { name: /principal/ }).click();
  await page.getByRole("button", { name: sample }).click();
}

test("historia 2: falta dinero, el saldo queda abierto y un segundo abono lo cierra", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/trabajo/actas");
  await page.getByRole("link", { name: /Acta 1|^1$/ }).first().click();
  for (const text of ["$30.000.000", "$6.000.000", "$26.200.000"]) await expect(page.locator("main")).toContainText(text);

  await statement(page, app, /falta dinero/);
  await page.getByRole("button", { name: "Importar 2 movimientos" }).click();
  await page.getByRole("link", { name: /ABONO ALCALDIA/ }).click();
  await page.getByRole("button", { name: "Revisar" }).first().click();
  await expect(page.getByText("Esperabas $26.200.000 y entraron $25.000.000. Quedan $1.200.000 por aclarar.")).toBeVisible();
  await noBarriers(page);
  await page.getByRole("button", { name: "Aplicar el abono" }).click();
  await expect(page.getByText("Todavía falta que lleguen $1.200.000 al banco.")).toBeVisible();

  await statement(page, app, /resto del cobro/);
  await expect(page.getByText("Este movimiento ya está registrado con el mismo identificador.")).toBeVisible();
  await page.getByRole("button", { name: "Importar 1 movimiento" }).click();
  await page.getByRole("link", { name: /VERDE SALDO/ }).click();
  await page.getByRole("button", { name: "Revisar" }).first().click();
  await expect(page.getByText("El valor recibido es exactamente el que esperabas.")).toBeVisible();
  await page.getByRole("button", { name: "Aplicar el abono" }).click();
  await expect(page.getByText("Pagada por completo.")).toBeVisible();
  const invoice = page.url();

  await page.goto(app.origin + "/dinero/bancos");
  await page.getByRole("link", { name: /COMISION/ }).click();
  await expect(page.getByRole("heading", { name: "Salieron $18.500" })).toBeVisible();

  await as(page, /Marta/);
  await page.goto(invoice);
  await page.getByRole("link", { name: /^CO-/ }).last().click();
  await expect(page.locator("main")).toContainText(/[Dd]ébito/);
});

test("gerencia abre una cifra de Hoy, llega al original y vuelve al mismo punto", async ({ page, app }) => {
  await practice(page, app);
  await as(page, /Andrés/);
  await page.goto(app.origin + "/hoy");
  await page.getByRole("link", { name: /Debes/ }).click();
  await expect(page.locator("h1")).toBeVisible();
  const list = page.url();
  await page.getByRole("link", { name: /TA-0990/ }).first().click();
  await expect(page.getByRole("heading", { name: /TA-0990/, level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "Historial" }).click();
  await expect(page.locator(".history li").first()).toBeVisible();
  await page.goBack();
  await page.goBack();
  if (page.url() !== list) await page.goForward();
  expect(page.url()).toBe(list);
});
