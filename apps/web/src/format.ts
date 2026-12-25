/** Money travels as text and is never turned into a floating point number. */
export function money(value: string | null | undefined, currency = "COP"): string {
  if (value === null || value === undefined || value === "") return "—";
  const negative = value.startsWith("-");
  const [whole = "0", cents = ""] = value.replace("-", "").split(".");
  const decimals = cents.replace(/0+$/, "");
  const body = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (decimals ? `,${decimals.padEnd(2, "0")}` : "");
  return `${negative ? "-" : ""}${currency === "COP" ? "$" : `${currency} `}${body}`;
}

export const isZero = (value: string | null | undefined) => !value || /^-?0*(\.0*)?$/.test(value);

/** "26.200.000,50" or "26200000.50" -> "26200000.50"; null when it cannot be read without guessing. */
export function parseNumber(text: string): string | null {
  let t = text.replace(/[$\s\u00a0]/g, "").replace(/^COP/i, "");
  if (t === "") return "";
  if (t.includes(",")) {
    if (!/^-?(\d+|\d{1,3}(\.\d{3})+),\d+$/.test(t)) return null;
    t = t.replace(/\./g, "").replace(",", ".");
  } else if (/^-?\d{1,3}(\.\d{3})+$/.test(t)) t = t.replace(/\./g, "");
  return /^-?\d+(\.\d+)?$/.test(t) ? t : null;
}

export function decimal(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const [whole = "0", rest = ""] = String(value).split(".");
  const decimals = rest.replace(/0+$/, "");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (decimals ? `,${decimals}` : "");
}

export function percent(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  return `${(Number(value) * 100).toFixed(1).replace(".", ",").replace(",0", "")} %`;
}

const DAY = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const MOMENT = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeStyle: "short" });

export function day(value: string | null | undefined): string {
  if (!value) return "—";
  return DAY.format(new Date(`${value.slice(0, 10)}T00:00:00Z`));
}

export function moment(value: string | null | undefined): string {
  if (!value) return "—";
  return MOMENT.format(new Date(value.includes("T") ? value : value.replace(" ", "T")));
}

export const today = () => {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
