import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, use, useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, company, newKey, session as sessionApi, type Company_ } from "./api";
import type { Meta, ResourceMeta, Row, Session } from "./types";

interface AppState {
  api: Company_;
  meta: Meta;
  session: Session;
  can: (cap: string) => boolean;
  advanced: boolean;
  chooseCompany: (id: string | null) => void;
  refresh: () => Promise<void>;
}
const Ctx = createContext<AppState | null>(null);

export function useApp(): AppState {
  const app = use(Ctx);
  if (!app) throw new Error("useApp outside AppProvider");
  return app;
}

export const useSession = () => useQuery({ queryKey: ["session"], queryFn: sessionApi.get, staleTime: Infinity });

export function AppProvider({ orgId, session, choose, children, waiting }: {
  orgId: string; session: Session; choose: (id: string | null) => void; children: ReactNode; waiting: (error: ApiError | null) => ReactNode;
}) {
  const client = useQueryClient();
  const api = useMemo(() => company(orgId), [orgId]);
  const meta = useQuery({ queryKey: [orgId, "meta"], queryFn: () => api.get<Meta>("meta") });
  if (!meta.data) return waiting(meta.error as ApiError | null);
  const caps = new Set(meta.data.me.caps);
  return (
    <Ctx value={{
      api, session, meta: meta.data, can: (cap) => caps.has(cap),
      advanced: session.user?.detail_level === "advanced", chooseCompany: choose,
      refresh: () => client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "session" }),
    }}>
      {children}
    </Ctx>
  );
}

/** Read something from the current company. `null` waits. */
export function useData<T = Row>(path: string | null) {
  const { api, meta } = useApp();
  return useQuery<T, ApiError>({
    queryKey: [meta.org.id, meta.me.membership, path],
    queryFn: () => api.get<T>(path as string),
    enabled: path !== null,
    placeholderData: (before) => before,
  });
}

/** Sends a change once. Retrying the same content reuses its key, so a lost answer never repeats the effect. */
export function useSubmit() {
  const { refresh } = useApp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const sent = useRef({ digest: "", key: "" });
  const run = useCallback(async <T,>(body: unknown, call: (key: string) => Promise<T>): Promise<T | null> => {
    const digest = JSON.stringify(body);
    if (sent.current.digest !== digest) sent.current = { digest, key: newKey() };
    setBusy(true);
    setError(null);
    try {
      const out = await call(sent.current.key);
      sent.current = { digest: "", key: "" };
      await refresh();
      return out;
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unexpected", "Algo falló en esta pantalla. Nada se envió.", {}, "Recarga la página.", "", true));
      return null;
    } finally {
      setBusy(false);
    }
  }, [refresh]);
  return { run, busy, error, clear: () => setError(null) };
}

export function useResource(name: string): ResourceMeta | undefined {
  return useApp().meta.resources[name];
}

const OWN: Record<string, string> = {
  documents: "/documentos/", bills: "/dinero/gastos/", invoices: "/dinero/por-cobrar/", payments: "/dinero/pagos/",
  projects: "/trabajo/proyectos/", claims: "/trabajo/actas/", "lab-orders": "/trabajo/ordenes/", offers: "/trabajo/ofertas/",
  "lab-quotes": "/trabajo/cotizaciones/", "bank-lines": "/dinero/bancos/",
};
export const LISTS: Record<string, string> = {
  bills: "/dinero/por-pagar", invoices: "/dinero/por-cobrar", payments: "/dinero/pagos", projects: "/trabajo/proyectos",
  claims: "/trabajo/actas", "lab-orders": "/trabajo/ordenes", offers: "/trabajo/ofertas", "lab-quotes": "/trabajo/cotizaciones",
  "bank-lines": "/dinero/bancos", documents: "/pendientes",
};
export const routeOf = (resource: string, id: string) => (OWN[resource] ?? `/r/${resource}/`) + id;
export const listOf = (resource: string) => LISTS[resource] ?? `/r/${resource}`;

/** True when the server says this action fits the record as it is now. */
export const applies = (when: Record<string, string | boolean>, row: Row) =>
  Object.entries(when).every(([k, v]) => (typeof v === "string" ? v.split(" ").includes(String(row[k])) : Boolean(row[k]) === v));
