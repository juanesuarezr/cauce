import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { z } from "zod";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { ApiError, send, session as api } from "../api";
import { Button, Dialog, Notice, Problem } from "../ui/base";
import { FieldShell } from "../ui/form";
import type { Session } from "../types";

export const Frame = ({ title, lead, children, trial }: { title: string; lead?: string; children: ReactNode; trial?: boolean }) => (
  <main className={trial ? "gate trial" : "gate"}>
    <div className="gate-in">
      <p className="brand"><img src="/icono.svg" alt="" width="32" height="32" /> Cauce</p>
      <h1>{title}</h1>
      {lead && <p className="lead">{lead}</p>}
      {children}
    </div>
    {trial && <picture className="device"><source srcSet="/hoy-oscuro.webp" media="(prefers-color-scheme: dark)" /><img src="/hoy-claro.webp" alt="La pantalla Hoy en un teléfono: lo siguiente por hacer y el dinero disponible" width="660" height="1430" /></picture>}
  </main>
);

const password = z.string().min(12, "Usa al menos 12 caracteres. Una frase fácil de recordar funciona bien.");
type Spec = { name: string; label: string; help?: string; type?: string; auto?: string };

/** Short forms with secrets: they are never kept as drafts. */
function SecretForm({ specs, schema, submit, danger, onSubmit, children }: { specs: Spec[]; schema: z.ZodType; submit: string; danger?: boolean; onSubmit: (v: Record<string, string>) => Promise<void>; children?: ReactNode }) {
  const form = useForm<Record<string, string>>({ resolver: zodResolver(schema as never) as never, defaultValues: Object.fromEntries(specs.map((s) => [s.name, ""])) });
  const [error, setError] = useState<ApiError | null>(null);
  return (
    <form className="form" noValidate onSubmit={form.handleSubmit(async (v) => {
      setError(null);
      try { await onSubmit(v); } catch (e) { if (e instanceof ApiError) { setError(e); for (const [k, m] of Object.entries(e.fields)) if (specs.some((s) => s.name === k)) form.setError(k, { message: m }); } else throw e; }
    })}>
      <Problem error={error} />
      {specs.map((s) => (
        <FieldShell key={s.name} id={s.name} label={s.label} help={s.help} required error={form.formState.errors[s.name]?.message as string}>
          <input id={s.name} type={s.type ?? "text"} autoComplete={s.auto} aria-invalid={form.formState.errors[s.name] ? true : undefined} aria-describedby={[s.help && `${s.name}-help`, form.formState.errors[s.name] && `${s.name}-error`].filter(Boolean).join(" ") || undefined} {...form.register(s.name)} />
        </FieldShell>
      ))}
      <div className="form-foot"><button className={`btn ${danger ? "danger" : "primary"}`} disabled={form.formState.isSubmitting}>{form.formState.isSubmitting ? "Un momento…" : submit}</button>{children}</div>
    </form>
  );
}

export function RecoveryCode({ code, onDone }: { code: string; onDone: () => void }) {
  const [kept, setKept] = useState(false);
  return (
    <>
      <p>Si olvidas la contraseña, este código te deja entrar una vez. No podemos mostrarlo de nuevo.</p>
      <p className="code" data-testid="codigo">{code}</p>
      <label className="option"><input type="checkbox" checked={kept} onChange={(e) => setKept(e.target.checked)} />Lo guardé en un lugar seguro, fuera de este equipo</label>
      <div className="form-foot"><Button kind="primary" disabled={!kept} onClick={onDone}>Continuar</Button></div>
    </>
  );
}

export const SIGN_UP = "/#cuenta";
// The license asks that whoever uses Cauce over a network can get its source. A modified version must point to its own.
export const SOURCE = "https://github.com/juanesuarezr/cauce";

/** Front door of the hosted service: an account of your own, or one tap to look around. */
function Trial({ onMode }: { onMode: (mode: "login" | "signup") => void }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const start = async () => {
    setBusy(true); setError(null);
    try { client.setQueryData(["session"], await api.post("demo")); void send("GET", "session/demo/spares", undefined, { "X-Background": "1" }).catch(() => {}); } catch (e) { setError(e as ApiError); setBusy(false); }
  };
  return (
    <Frame trial title="Las cuentas de tu empresa, paso a paso" lead="Cauce ayuda a empresas de servicios técnicos a registrar gastos, cobrar proyectos y pagar sin perder el hilo.">
      <Problem error={error} />
      <div className="actions">
        <Button kind="primary" disabled={busy} onClick={() => onMode("signup")}>Crear cuenta</Button>
        <Button disabled={busy} onClick={() => void start()}>{busy ? "Preparando el ejemplo…" : "Probar sin cuenta"}</Button>
      </div>
      <p>¿Ya tienes cuenta? <button type="button" className="link" onClick={() => onMode("login")}>Entra</button></p>
      <p className="small">La prueba abre una empresa ficticia que se borra a los tres días. No subas documentos reales ahí.</p>
      <p className="small">Cauce es de código abierto. <a href={SOURCE}>Ver el código y la licencia</a></p>
    </Frame>
  );
}

export function Access({ session }: { session: Session }) {
  const client = useQueryClient();
  const [mode, setMode] = useState<"front" | "signup" | "login" | "recover">(() => (!session.demo ? "login" : location.hash === "#cuenta" ? "signup" : "front"));
  const [pending, setPending] = useState<Session | null>(null);
  const enter = (s: Session) => { if (s.recovery_code) setPending(s); else client.setQueryData(["session"], s); };
  if (pending?.recovery_code)
    return <Frame title="Guarda tu código de recuperación"><RecoveryCode code={pending.recovery_code} onDone={() => { client.removeQueries({ predicate: (q) => q.queryKey[0] !== "session" }); client.setQueryData(["session"], { ...pending, recovery_code: undefined }); }} /></Frame>;
  if (mode === "front") return <Trial onMode={setMode} />;
  if (mode === "signup" || (session.setup_needed && !session.demo))
    return session.launched || session.demo ? (
      <Frame title={session.demo ? "Crea tu cuenta" : "Bienvenida a tu espacio"} lead={session.demo ? "Después abres tu empresa. Solo la ven las personas que tú agregues." : "Cauce te ayuda a registrar, cobrar y pagar sin perder el hilo. Todo queda en este equipo."}>
        <SecretForm submit="Crear mi cuenta" schema={z.object({ display_name: z.string().trim().min(2, "Escribe cómo quieres que te llamemos."), username: z.string().trim().regex(/^[\w.@+-]{3,60}$/, "Usa al menos 3 letras o números, sin espacios."), password })}
          specs={[
            { name: "display_name", label: "¿Cómo te llamas?", auto: "name" },
            { name: "username", label: "Usuario para entrar", help: "Una palabra corta, sin espacios.", auto: "username" },
            { name: "password", label: "Contraseña", help: "Mínimo 12 caracteres. Una frase corta es fácil de recordar.", type: "password", auto: "new-password" },
          ]}
          onSubmit={async (v) => { history.replaceState(null, "", location.pathname + location.search); enter(await api.post(session.demo ? "signup" : "setup", v)); }}>
          {session.demo && <Button kind="quiet" onClick={() => setMode("login")}>Ya tengo cuenta</Button>}
        </SecretForm>
        {session.demo && <p className="small">Tus datos y archivos se guardan en un servidor en la nube. Descarga tu información de vez en cuando desde Más › Conexiones y diagnóstico.</p>}
      </Frame>
    ) : (
      <Frame title="Abre Cauce desde su ventana" lead="Para proteger tu información, la primera cuenta solo se crea desde el programa instalado.">
        <p>Busca la ventana de Cauce en tu equipo y pulsa «Abrir».</p>
      </Frame>
    );
  return mode === "login" ? (
    <Frame title="Entra a Cauce">
      <SecretForm key="login" submit="Entrar" schema={z.object({ username: z.string().min(1, "Escribe tu usuario."), password: z.string().min(1, "Escribe tu contraseña.") })}
        specs={[{ name: "username", label: "Usuario", auto: "username" }, { name: "password", label: "Contraseña", type: "password", auto: "current-password" }]}
        onSubmit={async (v) => enter(await api.post("login", v))}>
        <Button kind="quiet" onClick={() => setMode("recover")}>Olvidé mi contraseña</Button>
      </SecretForm>
      {session.demo && <p>¿No tienes cuenta? <button type="button" className="link" onClick={() => setMode("signup")}>Créala</button></p>}
    </Frame>
  ) : (
    <Frame title="Recupera tu acceso" lead="Usa el código que guardaste al crear tu cuenta. Recibirás uno nuevo.">
      <SecretForm key="recover" submit="Cambiar contraseña" schema={z.object({ username: z.string().min(1, "Escribe tu usuario."), code: z.string().min(1, "Escribe el código."), password })}
        specs={[{ name: "username", label: "Usuario", auto: "username" }, { name: "code", label: "Código de recuperación", auto: "off" }, { name: "password", label: "Contraseña nueva", help: "Mínimo 12 caracteres.", type: "password", auto: "new-password" }]}
        onSubmit={async (v) => enter(await api.post("recover", v))}>
        <Button kind="quiet" onClick={() => setMode("login")}>Volver</Button>
      </SecretForm>
      <p className="small">Si no tienes el código, otra persona que administre la empresa puede asignarte una contraseña nueva.</p>
    </Frame>
  );
}

const LINES: [string, string][] = [["hydraulic", "Hidráulica"], ["environmental", "Consultoría ambiental"], ["supervision", "Interventoría y supervisión"], ["lab", "Laboratorio de aguas"], ["other", "Otros servicios técnicos"]];
export const NEEDS: { key: string; label: string; to: string; lines?: string[] }[] = [
  { key: "bill", label: "Subir una factura", to: "/pendientes?subir=1" },
  { key: "claim", label: "Cobrar un proyecto", to: "/trabajo/proyectos", lines: ["hydraulic", "environmental", "supervision", "other"] },
  { key: "lab", label: "Registrar una orden de agua", to: "/trabajo/ordenes", lines: ["lab"] },
  { key: "bank", label: "Organizar mis cuentas", to: "/dinero/bancos" },
];

/** First company: practice or real. One question at a time. */
export function Onboarding({ session, onOpen, onCancel }: { session: Session; onOpen: (id: string, to: string) => void; onCancel?: () => void }) {
  const client = useQueryClient();
  const [step, setStep] = useState<"start" | "lines" | "data" | "need">("start");
  const [lines, setLines] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [created, setCreated] = useState("");
  async function create(body: object) {
    setBusy(true); setError(null);
    try {
      const org = await send<{ id: string }>("POST", "organizations", body);
      await client.invalidateQueries({ queryKey: ["session"] });
      return org.id;
    } catch (e) { setError(e as ApiError); return ""; } finally { setBusy(false); }
  }
  if (step === "start") {
    const practice = session.companies?.find((c) => c.mode === "practice");
    return (
      <Frame title={`Hola, ${session.user?.name ?? ""}`} lead="¿Cómo quieres empezar?">
        <Problem error={error} />
        <div className="choices">
          <button type="button" className="choice" disabled={busy} onClick={async () => { const id = practice?.id ?? await create({ mode: "practice" }); if (id) onOpen(id, "/hoy"); }}>
            <strong>Practicar con un ejemplo</strong><span>Una empresa ficticia con facturas, proyectos y órdenes. Nada sale de ahí.</span>
          </button>
          <button type="button" className="choice" disabled={busy} onClick={() => setStep("lines")}>
            <strong>Empezar con mi empresa</strong><span>Un espacio vacío para tus datos. Puedes completar los impuestos después.</span>
          </button>
        </div>
        {busy && <p role="status">Preparando tu espacio</p>}
        {onCancel && <Button kind="quiet" onClick={onCancel}>Volver</Button>}
      </Frame>
    );
  }
  if (step === "lines")
    return (
      <Frame title="¿En qué trabaja tu empresa?" lead="Elige todo lo que aplique. Así mostramos solo lo que necesitas.">
        <fieldset className="field"><legend className="sr-only">Líneas de trabajo</legend><div className="options column">
          {LINES.map(([k, l]) => <label key={k} className="option"><input type="checkbox" checked={lines.includes(k)} onChange={(e) => setLines(e.target.checked ? [...lines, k] : lines.filter((x) => x !== k))} />{l}</label>)}
        </div></fieldset>
        <div className="form-foot"><Button kind="primary" disabled={!lines.length} onClick={() => setStep("data")}>Continuar</Button><Button kind="quiet" onClick={() => setStep("start")}>Volver</Button></div>
      </Frame>
    );
  if (step === "data")
    return (
      <Frame title="Los datos básicos" lead="Solo el nombre es necesario ahora. Lo demás puede esperar.">
        <Problem error={error} />
        <SecretForm submit="Crear mi empresa" schema={z.object({ name: z.string().trim().min(2, "Escribe el nombre de tu empresa."), nit: z.string().trim(), municipality: z.string().trim() })}
          specs={[{ name: "name", label: "Nombre de la empresa", auto: "organization" }, { name: "nit", label: "NIT, sin dígito de verificación", help: "Es el número tributario de la empresa. Puedes dejarlo en blanco.", auto: "off" }, { name: "municipality", label: "Municipio", help: "Puedes dejarlo en blanco.", auto: "address-level2" }]}
          onSubmit={async (v) => { const id = await create({ mode: "real", lines, ...v }); if (id) { setCreated(id); setStep("need"); } }}>
          <Button kind="quiet" onClick={() => setStep("lines")}>Volver</Button>
        </SecretForm>
      </Frame>
    );
  return (
    <Frame title="¿Qué necesitas hacer primero?" lead="Puedes cambiar de idea en cualquier momento.">
      <div className="choices">{NEEDS.filter((n) => !n.lines || n.lines.some((l) => lines.includes(l))).map((n) => <button key={n.key} type="button" className="choice" onClick={() => onOpen(created, n.to)}><strong>{n.label}</strong></button>)}</div>
    </Frame>
  );
}

/** Asked again before sensitive changes. */
export function PasswordDialog({ onClose }: { onClose: (ok: boolean) => void }) {
  return (
    <Dialog title="Confirma que eres tú" onClose={() => onClose(false)}>
      <p>Este cambio es delicado. Escribe tu contraseña para seguir.</p>
      <SecretForm submit="Confirmar" schema={z.object({ password: z.string().min(1, "Escribe tu contraseña.") })} specs={[{ name: "password", label: "Contraseña", type: "password", auto: "current-password" }]}
        onSubmit={async (v) => { await send("POST", "session/reauth", v); onClose(true); }} />
    </Dialog>
  );
}
export { SecretForm, Notice };
