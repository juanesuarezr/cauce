import { expect, it } from "vitest";
import { GUIDES, guideFor, searchHelp, TERMS } from "./help";

it.each([["pago incompleto", "recibir-pago"], ["plata que sale", "pagar"]])("«%s» lleva a la guía correcta", (words, guide) => {
  expect(searchHelp(words).guides[0]?.id).toBe(guide);
});
it("encuentra términos sin tildes", () => expect(searchHelp("retencion").terms.length).toBeGreaterThan(0));
it("cada pantalla tiene una guía completa", () => {
  expect(guideFor("/dinero/por-pagar", []).id).toBeTruthy();
  for (const g of GUIDES) expect(g.steps.length, g.id).toBeGreaterThan(1);
  expect(TERMS.length).toBeGreaterThan(10);
});
