import type { paths } from "./schema";
import type { Page, Row, Session } from "./types";

type Company = "/api/v1/organizations/{org_id}/";
type Short<K> = K extends `${Company}${infer R}` ? R : never;
/** Every POST path of the published contract, without the company prefix. */
export type CommandPath = { [K in keyof paths]: paths[K] extends { post: object } ? Short<K> : never }[keyof paths];
type BodyOf<P extends string> = paths[`${Company}${P}` & keyof paths] extends {
  post: { requestBody?: { content: { "application/json": infer B } } };
}
  ? B
  : Record<string, never>;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
    readonly nextAction = "",
    readonly support = "",
    readonly retryable = false,
    readonly data: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

let csrf = "";
let askPassword: (() => Promise<boolean>) | null = null;
let onSignedOut: (() => void) | null = null;
export const onReauth = (fn: typeof askPassword) => void (askPassword = fn);
export const onExpired = (fn: typeof onSignedOut) => void (onSignedOut = fn);

function flat(errors: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  const walk = (v: unknown, at: string) => {
    if (typeof v === "string") out[at] = v;
    else if (Array.isArray(v) && v.every((x) => typeof x === "string")) out[at] = v.join(" ");
    else if (v && typeof v === "object")
      for (const [k, x] of Object.entries(v)) if (x && (typeof x !== "object" || Object.keys(x).length)) walk(x, at ? `${at}.${k}` : k);
  };
  walk(errors, "");
  return out;
}

let called = Date.now();
export const lastCall = () => called;

export async function send<T>(method: string, url: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const form = body instanceof FormData;
  if (!headers["X-Background"]) called = Date.now();
  let res: Response;
  try {
    res = await fetch(`/api/v1/${url}`, {
      method,
      credentials: "same-origin",
      headers: {
        ...(method === "GET" ? {} : { "X-CSRFToken": csrf }),
        ...(body !== undefined && !form ? { "Content-Type": "application/json" } : {}),
        ...headers,
      },
      ...(body === undefined ? {} : { body: form ? body : JSON.stringify(body) }),
    });
  } catch {
    throw new ApiError(0, "offline", "Cauce no responde. Lo que escribiste sigue aquí.", {}, location.protocol === "https:" ? "Revisa tu conexión y reintenta." : "Abre Cauce desde su ventana y reintenta.", "", true);
  }
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (res.ok) {
    if (typeof data["csrf"] === "string") csrf = data["csrf"];
    return data as T;
  }
  if (res.status === 413) data["message"] ??= "El archivo es demasiado grande para subirlo aquí.";
  const code = String(data["code"] ?? "error");
  if (code === "reauth_required" && askPassword && (await askPassword())) return send(method, url, body, headers);
  if (res.status === 401 && code === "not_authenticated") onSignedOut?.();
  throw new ApiError(
    res.status, code, String(data["message"] ?? "No pudimos completar esta acción."), flat(data["field_errors"]),
    String(data["next_action"] ?? ""), String(data["correlation_id"] ?? ""), Boolean(data["retryable"]), data,
  );
}

export const newKey = () => crypto.randomUUID();

export function company(orgId: string) {
  const base = `organizations/${orgId}/`;
  return {
    base: `/api/v1/${base}`,
    get: <T = Row>(path: string) => send<T>("GET", base + path),
    list: <T = Row>(path: string) => send<Page<T>>("GET", base + path),
    create: (resource: string, body: object, key: string) => send<Row>("POST", base + resource, body, { "Idempotency-Key": key }),
    edit: (resource: string, row: Pick<Row, "id" | "version">, body: object) =>
      send<Row>("PATCH", `${base}${resource}/${row.id}`, body, { "If-Match": `"${row.version}"` }),
    /** Typed call for screens written by hand. */
    run: <P extends CommandPath, T = Row>(path: P, body: BodyOf<P>, options: { on?: Pick<Row, "id" | "version">; key: string }) =>
      send<T>("POST", base + (options.on ? path.replace("{id}", options.on.id) : path), body, commandHeaders(options)),
    /** Same call for actions described by the server at run time. */
    act: <T = Row>(path: string, body: object, options: { on?: Pick<Row, "id" | "version">; key: string }) =>
      send<T>("POST", base + (options.on ? path.replace("{id}", options.on.id) : path), body, commandHeaders(options)),
    upload: <T>(path: string, form: FormData) => send<T>("POST", base + path, form),
    put: <T>(path: string, body: object) => send<T>("PUT", base + path, body),
    remove: (path: string) => send("DELETE", base + path),
  };
}
export type Company_ = ReturnType<typeof company>;

const commandHeaders = (o: { on?: Pick<Row, "version">; key: string }) => ({
  "Idempotency-Key": o.key,
  ...(o.on ? { "If-Match": `"${o.on.version}"` } : {}),
});

export const session = {
  get: () => send<Session>("GET", "session"),
  post: (path: string, body: object = {}) => send<Session>("POST", `session/${path}`, body),
  account: (body: object) => send<Session>("PATCH", "session/account", body),
};
