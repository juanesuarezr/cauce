import { describe, expect, it } from "vitest";
import { isZero, money, parseNumber, percent, plural } from "./format";

describe("dinero", () => {
  it.each([
    ["26200000", "$26.200.000"],
    ["26200000.50", "$26.200.000,50"],
    ["-15000.00", "-$15.000"],
    ["0.00", "$0"],
    ["99999999999999999.99", "$99.999.999.999.999.999,99"], // beyond what a float can hold
  ])("%s se muestra como %s", (raw, shown) => expect(money(raw)).toBe(shown));

  it("un dato que falta no se muestra como cero", () => expect(money(null)).toBe("—"));

  it.each([
    ["26.200.000", "26200000"],
    ["26.200.000,50", "26200000.50"],
    ["$ 1.785.000", "1785000"],
    ["1500.5", "1500.5"],
    ["-10", "-10"],
    ["", ""],
  ])("lee «%s»", (typed, value) => expect(parseNumber(typed)).toBe(value));

  it.each(["1,234,567", "12.34,5x", "1.2.3", "abc"])("no adivina «%s»", (typed) => expect(parseNumber(typed)).toBeNull());

  it("reconoce el cero en cualquier escritura", () => {
    expect(["0", "0.00", "-0.00", ""].every(isZero)).toBe(true);
    expect(isZero("0.01")).toBe(false);
  });
  it("escribe porcentajes y plurales", () => {
    expect(percent("0.19")).toBe("19 %");
    expect(plural(1, "factura", "facturas")).toBe("1 factura");
  });
});
