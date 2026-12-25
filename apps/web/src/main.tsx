import "@fontsource-variable/inter/index.css";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";
import { z } from "zod";
import { ApiError, onExpired, onReauth, session as sessionApi } from "./api";
import { AppProvider, useSession } from "./app";
import { router } from "./routes";
import { Access, Onboarding, PasswordDialog } from "./screens/access";
import { AUTHORIZE, Authorize } from "./screens/connect";
import { Announcer, Button, Problem } from "./ui/base";
import "./styles.css";

z.config({ jitless: true }); // the content policy forbids building code from text

const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: (n, e) => n < 2 && e instanceof ApiError && e.status === 0, refetchOnWindowFocus: true } },
});

// Only the identifier of the last company opened; business data never stays in the browser.
const LAST = "cauce.empresa";

function Root() {
  const session = useSession();
  const [orgId, setOrg] = useState<string | null>(() => localStorage.getItem(LAST));
  const [adding, setAdding] = useState(false);
  const [asking, setAsking] = useState<((ok: boolean) => void) | null>(null);
  const [claiming, setClaiming] = useState(() => location.hash.startsWith("#inicio="));

  const choose = useCallback((id: string | null) => {
    if (id) localStorage.setItem(LAST, id);
    else setAdding(true);
    if (id) { setAdding(false); setOrg(id); }
  }, []);
  useEffect(() => {
    onReauth(() => new Promise((resolve) => setAsking(() => resolve)));
    onExpired(() => void client.invalidateQueries({ queryKey: ["session"] }));
  }, []);
  useEffect(() => {
    if (!claiming) return;
    const secret = location.hash.slice("#inicio=".length);
    history.replaceState(null, "", location.pathname);
    sessionApi.get().then(() => sessionApi.post("claim", { secret })).then((s) => client.setQueryData(["session"], s), () => client.invalidateQueries({ queryKey: ["session"] })).finally(() => setClaiming(false));
  }, [claiming]);

  if (claiming || (!session.data && !session.error)) return <main className="gate"><p role="status">Preparando tu espacio</p></main>;
  if (!session.data) return <main className="gate"><Problem error={session.error as ApiError} retry={() => void session.refetch()} /></main>;
  const s = session.data;
  if (!s.authenticated) return <Access session={s} />;
  const companies = s.companies ?? [];
  const current = companies.find((c) => c.id === orgId) ?? companies[0];
  if (!current && !adding) setAdding(true); // stays in the welcome steps after the company exists
  if (!current || adding)
    return <Onboarding session={s} onCancel={current ? () => setAdding(false) : undefined} onOpen={(id, to) => { choose(id); if (location.pathname !== AUTHORIZE) void router.navigate(to); }} />;
  if (location.pathname === AUTHORIZE) return <Authorize session={s} first={current.id} />;
  return (
    <AppProvider key={current.id} orgId={current.id} session={s} choose={choose}
      waiting={(error) => <main className="gate">{error ? <Problem error={error} retry={() => void client.invalidateQueries()}><Button onClick={() => void sessionApi.post("logout").then(() => client.invalidateQueries())}>Salir</Button></Problem> : <p role="status">Abriendo {current.name}</p>}</main>}>
      <RouterProvider router={router} />
      <Announcer />
      {asking && <PasswordDialog onClose={(ok) => { asking(ok); setAsking(null); }} />}
    </AppProvider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode><QueryClientProvider client={client}><Root /></QueryClientProvider></StrictMode>,
);
