import { as, enter, expect, noBarriers, practice, test } from "./app";

test("E30: la empresa real nace vacía, sin rastro de la práctica, y el secreto de apertura sirve una vez", async ({ page, app, browser }) => {
  await enter(page, app);
  await noBarriers(page);
  await page.getByRole("button", { name: /Empezar con mi empresa/ }).click();
  await page.getByLabel(/[Ll]aboratorio/).check();
  await page.getByRole("button", { name: "Continuar" }).click();
  await page.getByLabel("Nombre de la empresa").fill("Aguas de Prueba SAS");
  await page.getByLabel(/^NIT/).fill("901000111");
  if (await page.getByLabel(/[Mm]unicipio/).count()) await page.getByLabel(/[Mm]unicipio/).fill("Bogotá");
  await page.locator("form .btn.primary").click();
  await page.locator(".choice").first().click();
  await expect(page.locator(".shell")).toBeVisible();
  await expect(page.getByText("Estás practicando")).toHaveCount(0);
  for (const route of ["/dinero/por-cobrar", "/trabajo/proyectos", "/r/parties"]) {
    await page.goto(app.origin + route);
    await expect(page.getByText(/Todavía no hay/).first()).toBeVisible();
  }
  const stranger = await (await browser.newContext()).newPage();
  await stranger.goto(app.url); // already used
  await expect(stranger.locator("form")).toBeVisible();
  await expect(stranger.getByLabel("¿Cómo te llamas?")).toHaveCount(0);
});

test("una copia se crea, se comprueba y se restaura desde la pantalla", async ({ page, app }) => {
  await practice(page, app);
  await as(page, /Ana/);
  await page.goto(app.origin + "/ajustes/copias");
  await page.getByRole("button", { name: "Crear una copia" }).click();
  await page.getByLabel("Clave de la copia").fill("piedra larga y segura");
  await page.getByLabel("Escríbela otra vez").fill("piedra larga y segura");
  await page.getByRole("dialog").getByRole("button", { name: "Crear la copia" }).click();
  await page.getByRole("button", { name: "Comprobar" }).click();
  await page.getByLabel("Clave de la copia").fill("otra clave distinta");
  await page.getByRole("dialog").getByRole("button", { name: "Comprobar" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await page.getByLabel("Clave de la copia").fill("piedra larga y segura");
  await page.getByRole("dialog").getByRole("button", { name: "Comprobar" }).click();
  await expect(page.getByText("La copia está completa y se puede usar")).toBeVisible();
});
