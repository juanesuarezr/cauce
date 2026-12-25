import { as, expect, noBarriers, practice, test } from "./app";

const PIXEL = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");

test("historia 1: una factura y su copia terminan en un solo gasto aprobado, y sigue ahí al reiniciar", async ({ page, app }) => {
  await practice(page, app);
  await page.goto(app.origin + "/pendientes?subir=1");
  await expect(page.getByText("Sube la factura que recibiste. Te ayudaremos a revisar los datos antes de guardarla.")).toBeVisible();
  await page.getByRole("button", { name: "Factura electrónica de un proveedor" }).click();

  await expect(page.getByRole("heading", { name: "Revisa los datos" })).toBeVisible();
  await expect(page.getByLabel("Total de la factura")).toHaveValue("4.998.000");
  await expect(page.getByText("Leído en el XML de la factura").first()).toBeVisible();
  await expect(page.getByLabel(/Proyecto que asume/)).toHaveValue(/RC-02/);
  await noBarriers(page);

  // The copy joins the same document instead of creating another one.
  await page.goto(app.origin + "/pendientes?subir=1");
  await page.getByRole("button", { name: /misma factura en PDF/ }).click();
  await expect(page.getByText(/Esta factura ya se registró el \d+ de [a-z]+\. Puedes comparar los dos archivos\./)).toBeVisible();
  await page.getByRole("link", { name: "Comparar facturas" }).click();
  await expect(page.getByRole("heading", { name: "Veces que llegó" })).toBeVisible();

  await page.getByLabel(/Proyecto que asume/).fill("RC-01");
  await page.getByRole("option", { name: /RC-01/ }).click();
  await page.getByRole("button", { name: "Guardar el gasto" }).click();
  await expect(page).toHaveURL(/dinero\/gastos/);
  const bill = page.url();
  await page.locator("main input[type=file]").first().setInputFiles({ name: "correo.png", mimeType: "image/png", buffer: PIXEL });
  await expect(page.getByText("Está completo. Puedes enviarlo a revisión.")).toBeVisible();
  await page.getByRole("button", { name: "Enviar a revisión" }).click();
  await expect(page.getByRole("dialog")).toContainText("$4.998.000");
  await expect(page.getByRole("dialog")).toContainText("No se envía ningún mensaje ni se mueve dinero.");
  await page.getByRole("dialog").getByRole("button", { name: "Enviar a revisión" }).click();
  await expect(page.getByText("Contabilidad lo está revisando.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Aprobar el gasto" })).toHaveCount(0); // Diana cannot approve

  await as(page, /Marta/);
  await page.goto(bill);
  await page.getByRole("button", { name: "Aprobar el gasto" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Aprobar el gasto" }).click();
  await expect(page.getByText("Aprobado. Ya hace parte de lo que debes.")).toBeVisible();

  await app.stop();
  await app.start();
  await page.goto(app.url.replace("/#", "/dinero/por-pagar#"));
  await expect(page.getByRole("link", { name: /TA-1048/ })).toHaveCount(1);
  await page.getByRole("link", { name: /TA-1048/ }).click();
  await page.getByRole("link", { name: /^CO-/ }).first().click();
  await expect(page.getByRole("heading", { name: /CO-/ })).toBeVisible();
  await expect(page.getByText("$4.998.000").first()).toBeVisible();
});
