import type { Page } from "@playwright/test";
import { as, expect, noBarriers, practice, test } from "./app";

async function event(page: Page, kind: string, what: string, cost: string, price?: string) {
  await page.getByRole("button", { name: "Crear novedad" }).click();
  const box = page.getByRole("dialog");
  await box.getByLabel(kind).check();
  await box.getByLabel("Descripción").fill(what);
  await box.getByLabel(/^Cantidad/).fill("1");
  await box.getByLabel(/^Costo/).fill(cost);
  if (price) await box.getByLabel(/^Precio acordado/).fill(price);
  await box.getByRole("button", { name: "Guardar" }).click();
  await expect(box).toHaveCount(0);
}

test("historia 3: el cliente paga lo que autorizó y la orden interna no crea otra venta", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/trabajo/ordenes");
  await page.getByRole("link", { name: /OS-0001/ }).click();
  await event(page, "Ampliación pedida por el cliente", "Metal adicional en dos muestras", "90000", "200000");
  await event(page, "Repetición asumida por el laboratorio", "Repetición por equipo sin verificar", "80000");
  await expect(page.getByText("Esta repetición cuesta dinero. Indica si la empresa asume el costo o si el cliente aprobó un cobro adicional.")).toBeVisible();
  await noBarriers(page);

  const card = (text: string) => page.locator(".notice", { hasText: text });
  await card("Repetición por equipo sin verificar").getByRole("button", { name: "Revisar cobro" }).click();
  await page.getByRole("dialog").getByLabel("Lo asume la empresa").check();
  await page.getByRole("dialog").locator(".btn.primary").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await card("Metal adicional").getByRole("button", { name: "Revisar cobro" }).click();
  await page.getByRole("dialog").getByLabel("Lo paga el cliente").check();
  await page.getByRole("dialog").locator(".btn.primary").click();
  await expect(page.getByRole("dialog").getByRole("alert").first()).toBeVisible(); // charging needs the client's approval
  await page.getByRole("dialog").getByLabel(/Aprobación|Constancia|Soporte/).fill("Correo de la jefa de planta, 5 de diciembre");
  await page.getByRole("dialog").locator(".btn.primary").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.getByRole("button", { name: "Qué se cobra" }).click();
  await expect(page.locator("main")).toContainText("$3.200.000");
  await expect(page.locator("main")).toContainText("Metal adicional en dos muestras");

  await page.goto(app.origin + "/trabajo/ordenes");
  await page.getByRole("link", { name: /OS-0002/ }).click();
  await expect(page.getByText("Este trabajo se incluirá en el costo del proyecto. No se creará otra venta.")).toBeVisible();
  await page.getByRole("link", { name: "Ver proyecto" }).click();
  await expect(page.getByRole("heading", { name: /RC-01/ })).toBeVisible();
  await expect(page.locator("main")).toContainText("$1.950.000");
  await as(page, /Marta/);
  await page.goto(app.origin + "/informes/pnl");
  await expect(page.locator("main")).toContainText("Trabajo de laboratorio trasladado"); // moved cost, not a second sale
});
