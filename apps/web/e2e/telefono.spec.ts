import { expect, noBarriers, practice, test } from "./app";

test.use({ viewport: { width: 390, height: 800 }, hasTouch: true });

test("en el teléfono se filtra, se busca y la acción principal queda al alcance del pulgar", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/dinero/por-pagar");
  await page.getByRole("button", { name: "Filtrar" }).tap();
  await page.getByRole("dialog").getByRole("combobox", { name: "Estado" }).selectOption("draft");
  await page.getByRole("button", { name: "Ver 1 registro" }).tap();
  await expect(page).toHaveURL(/status=draft/);
  await expect(page.getByRole("button", { name: /^Filtrar/ })).toContainText("1");

  // The whole row opens the record, not only its name.
  await page.locator(".cards li").first().tap({ position: { x: 200, y: 62 } });
  await expect(page).toHaveURL(/dinero\/gastos/);
  const main = page.getByRole("button", { name: "Enviar a revisión" });
  await expect(main).toBeInViewport({ ratio: 1 });
  await page.mouse.wheel(0, 2000);
  await expect(main).toBeInViewport({ ratio: 1 });
  await noBarriers(page);

  // The account sheet covers the bottom bar, so its last option can be pressed.
  await page.getByLabel(/^Tu cuenta/).tap();
  await page.getByRole("radio", { name: "Avanzado" }).tap();
  await expect(page.getByRole("radio", { name: "Avanzado" })).toBeChecked();
  await page.getByRole("button", { name: "Salir" }).tap({ trial: true });
  await page.touchscreen.tap(60, 200);
  await expect(page.getByRole("button", { name: "Salir" })).toBeHidden();
  await page.goto(app.origin + "/hoy");

  await page.getByRole("button", { name: "Buscar", exact: true }).tap();
  await page.locator("#buscar").fill("acueducto");
  await page.locator(".search-pop a").first().tap();
  await expect(page.locator(".search-pop")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test("en el teléfono la hoja sigue al dedo, vuelve si la sueltas pronto y se cierra si la lanzas", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/dinero/por-pagar");
  await page.getByRole("button", { name: "Filtrar" }).tap();
  const sheet = page.getByRole("dialog");
  const drag = async (to: number, pause: number) => {
    const from = (await sheet.getByRole("heading").boundingBox())!;
    await page.mouse.move(from.x + 10, from.y + 5);
    await page.mouse.down();
    await page.mouse.move(from.x + 10, from.y + 5 + to, { steps: 6 });
    await page.waitForTimeout(pause); // a finger that rests before letting go carries no speed
    await page.mouse.move(from.x + 10, from.y + 6 + to);
  };
  await expect(sheet).toBeInViewport({ ratio: 1 });
  await page.waitForTimeout(500);
  await drag(60, 150);
  await expect(sheet).toHaveAttribute("style", /translateY\(\d/);
  await page.mouse.up();
  await expect(sheet).not.toHaveAttribute("style", /translateY/);
  await drag(220, 0);
  await page.mouse.up();
  await expect(sheet).toHaveCount(0);
});
