import { expect, practice, test } from "./app";

test("abre, practica y navega", async ({ page, app }) => {
  await practice(page, app);
  for (const name of ["Pendientes", "Trabajo", "Dinero", "Informes", "Más"]) {
    await page.locator(".side").getByRole("link", { name, exact: true }).click();
    await expect(page.locator("h1")).toHaveText(name);
  }
});
