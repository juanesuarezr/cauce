import { expect, noBarriers, practice, test } from "./app";

test("E31: teclado, pantalla estrecha, ayuda y regreso sin perder datos", async ({ page, app }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await practice(page, app);
  await page.goto(app.origin + "/pendientes?subir=1");
  await page.getByRole("button", { name: "Factura electrónica de un proveedor" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Revisa los datos" })).toBeVisible();
  const date = page.getByLabel("Fecha de la factura");
  await date.fill("");
  await page.getByRole("button", { name: "Guardar el gasto" }).focus();
  await page.keyboard.press("Enter");
  await expect(date).toBeFocused();
  await expect(date).toHaveAttribute("aria-invalid", "true");
  await date.fill("2026-12-04");
  await page.getByLabel("Qué se compró").fill("Levantamiento corregido");
  await page.getByRole("button", { name: "Necesito ayuda" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Registrar un gasto" })).toBeFocused();
  await noBarriers(page);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Necesito ayuda" })).toBeFocused();
  await expect(date).toHaveValue("2026-12-04");
  await expect(page.getByLabel("Qué se compró")).toHaveValue("Levantamiento corregido");
  await page.getByRole("button", { name: "Guardar el gasto" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/dinero\/gastos/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test("volver conserva filtros, orden y página", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/trabajo/proyectos?status=active&sort=-name");
  await page.locator("main table a, main .cards a").first().click();
  await expect(page).toHaveURL(/proyectos\/./);
  await page.goBack();
  await expect(page).toHaveURL(/status=active&sort=-name/);
});
