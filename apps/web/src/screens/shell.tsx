import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, ScrollRestoration, useLocation, useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { lastCall, session as sessionApi } from "../api";
import { routeOf, useApp, useData } from "../app";
import { Button, Dialog, Icon, LinkButton, Menu, PageHead } from "../ui/base";
import { SIGN_UP, SOURCE } from "./access";
import { CreateDialog } from "../ui/form";
import { HelpPanel } from "./help";

const NAV: { to: string; label: string; icon: Parameters<typeof Icon>[0]["name"]; cap?: string; mobile: boolean }[] = [
  { to: "/hoy", label: "Hoy", icon: "hoy", mobile: true },
  { to: "/pendientes", label: "Pendientes", icon: "pendientes", mobile: true },
  { to: "/trabajo", label: "Trabajo", icon: "trabajo", mobile: true },
  { to: "/dinero", label: "Dinero", icon: "dinero", mobile: false },
  { to: "/informes", label: "Informes", icon: "informes", cap: "report.read", mobile: false },
  { to: "/mas", label: "Más", icon: "mas", mobile: true },
];
const MONEY = ["invoice.read", "bill.read", "bank.read", "payment.read", "expense.read"];

/** Asks before the session ends for lack of use; unsaved forms are already kept as drafts. */
function IdleWarning({ minutes }: { minutes: number }) {
  const [near, setNear] = useState(false);
  useEffect(() => {
    // One minute earlier than it seems: the server notes activity once a minute.
    const t = setInterval(() => setNear(Date.now() - lastCall() > (minutes - 3) * 60_000), 5_000);
    return () => clearInterval(t);
  }, [minutes]);
  if (!near) return null;
  const stay = () => { setNear(false); void sessionApi.get(); };
  return <Dialog title="¿Sigues aquí?" onClose={stay}><p>Tu sesión se cerrará en unos dos minutos para proteger la información.</p><div className="form-foot"><Button kind="primary" onClick={stay}>Seguir trabajando</Button></div></Dialog>;
}

export function Shell() {
  const { meta, session, chooseCompany, can, advanced, api, refresh } = useApp();
  const [help, setHelp] = useState(false);
  const [creating, setCreating] = useState(false);
  const client = useQueryClient();
  const helpButton = useRef<HTMLButtonElement>(null);
  const location = useLocation();
  const online = useOnline();
  const nav = NAV.filter((n) => (n.cap ? can(n.cap) : n.to === "/dinero" ? MONEY.some(can) : n.to === "/trabajo" ? can("project.read") || can("lab.read") : true));
  const setLevel = async (level: string) => client.setQueryData(["session"], await sessionApi.account({ detail_level: level }));
  // The trial stays behind: an account starts with its own companies.
  const leave = () => void sessionApi.post("logout").then(() => { window.history.replaceState(null, "", SIGN_UP); window.location.reload(); });
  return (
    <div className="shell">
      <IdleWarning minutes={session.idle_minutes} />
      <a href="#contenido" className="skip">Ir al contenido</a>
      {meta.org.mode === "practice" && (
        <div className="practice" role="note">
          <strong><span className="wide-text">Estás practicando. Nada saldrá de este espacio</span><span className="phone-text" title="Nada saldrá de este espacio">Práctica</span></strong>
          {meta.personas.length > 1 && (
            <label><span className="see-as">Ver como</span> <select value={meta.me.membership} onChange={(e) => void fetchPersona(api, e.target.value).then(refresh)}>
              {meta.personas.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.roles[0]})</option>)}
            </select></label>
          )}
          {session.visitor && <Button kind="quiet" onClick={leave}>Crear cuenta</Button>}
        </div>
      )}
      <header className="top">
        <Link to="/hoy" className="brand" aria-label="Cauce, ir a Hoy"><img src="/icono.svg" alt="" width="26" height="26" /><span>Cauce</span></Link>
        <label className="company"><span className="sr-only">Empresa</span>
          <select value={meta.org.id} onChange={(e) => chooseCompany(e.target.value === "+" ? null : e.target.value)}>
            {session.companies?.map((c) => <option key={c.id} value={c.id}>{c.name}{c.mode === "practice" ? " (práctica)" : ""}</option>)}
            {!session.visitor && <option value="+">Abrir otra empresa…</option>}
          </select>
        </label>
        <Search />
        <Button kind="primary" className="create" onClick={() => setCreating(true)} data-help="crear-general">Crear</Button>
        <button ref={helpButton} type="button" className="btn plain help-btn" aria-expanded={help} aria-label="Necesito ayuda" onClick={() => setHelp(!help)}><Icon name="ayuda" /><span>Necesito ayuda</span></button>
        <Menu className="account" summary={<summary className="btn quiet" aria-label={`Tu cuenta: ${session.user?.name}`}>{initials(session.user?.name ?? "")}</summary>}>
            <p><strong>{session.user?.name}</strong><br /><span className="small">{meta.me.role_labels.join(", ")}</span></p>
            <fieldset className="field"><legend>Nivel de detalle</legend><div className="options column">
              <label className="option"><input type="radio" name="nivel" checked={!advanced} onChange={() => void setLevel("guided")} />Guiado</label>
              <label className="option"><input type="radio" name="nivel" checked={advanced} onChange={() => void setLevel("advanced")} />Avanzado</label>
            </div></fieldset>
            {session.assistants && <Link to="/ajustes/asistentes">Usar desde ChatGPT o Claude</Link>}
            {!session.visitor && <Link to="/ajustes/personas">Contraseña y sesiones</Link>}
            <a href={SOURCE} target="_blank" rel="noreferrer">Código fuente y licencia</a>
            <button type="button" onClick={() => void sessionApi.post("logout").then(() => { client.clear(); location.pathname !== "/" ? window.location.assign("/") : window.location.reload(); })}>{session.visitor ? "Terminar la prueba" : "Salir"}</button>
        </Menu>
      </header>
      {!online && <p className="offline" role="status">Cauce no responde. Puedes seguir leyendo; los cambios esperan hasta que vuelva.</p>}
      <nav className="side" aria-label="Principal">
        <ul>
          {nav.map((n) => <li key={n.to} className={n.mobile ? "" : "wide-only"}><NavLink to={n.to} className={({ isActive }) => (isActive || (n.to === "/hoy" && location.pathname === "/") || (n.to === "/mas" && /^\/(r|ajustes|nomina|impuestos|libros|automatizaciones|cierre)/.test(location.pathname)) ? "on" : "")}><Icon name={n.icon} /><span>{n.label}</span></NavLink></li>)}
          <li className="narrow-only create-nav"><button type="button" onClick={() => setCreating(true)}><Icon name="crear" /><span>Crear</span></button></li>
        </ul>
      </nav>
      <main id="contenido" tabIndex={-1}><Outlet /></main>
      {help && <HelpPanel onClose={() => { setHelp(false); helpButton.current?.focus(); }} />}
      {creating && <CreateMenu onClose={() => setCreating(false)} />}
      <ScrollRestoration />
    </div>
  );
}
const fetchPersona = (api: ReturnType<typeof useApp>["api"], persona: string) => api.act("persona", { persona }, { key: crypto.randomUUID() });
const initials = (name: string) => name.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();

function useOnline() {
  const [ok, set] = useState(true);
  useEffect(() => {
    let on = true;
    const check = () => fetch("/api/v1/ready", { method: "HEAD" }).then((r) => on && set(r.ok), () => on && set(false));
    const t = setInterval(() => { if (!document.hidden) void check(); }, 20_000);
    return () => { on = false; clearInterval(t); };
  }, []);
  return ok;
}

function Search() {
  const [text, setText] = useState("");
  const [shown, setShown] = useState(false); // on a phone it opens over the header
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (shown) input.current?.focus(); }, [shown]);
  const [asked, setAsked] = useState("");
  const navigate = useNavigate();
  const box = useRef<HTMLDivElement>(null);
  const found = useData<{ results: { resource: string; kind: string; id: string; label: string }[] }>(asked.length >= 2 ? `search?q=${encodeURIComponent(asked)}` : null);
  useEffect(() => { const t = setTimeout(() => setAsked(text.trim()), 250); return () => clearTimeout(t); }, [text]);
  const open = asked.length >= 2 && text.length >= 2;
  const move = (step: number) => {
    const items = [...(box.current?.querySelectorAll<HTMLElement>("input, a") ?? [])];
    items[Math.max(0, Math.min(items.length - 1, items.indexOf(document.activeElement as HTMLElement) + step))]?.focus();
  };
  return (
    <>
    <button type="button" className="btn quiet search-btn" aria-label="Buscar" onClick={() => setShown(true)}><Icon name="buscar" /></button>
    <div className={`search${shown ? " shown" : ""}`} ref={box} role="search" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) { setText(""); setShown(false); } }}
      onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); move(1); } if (e.key === "ArrowUp") { e.preventDefault(); move(-1); } if (e.key === "Escape") { setText(""); setShown(false); } }}>
      <form onSubmit={(e) => { e.preventDefault(); const r = found.data?.results[0]; if (r && asked === text.trim()) { setText(""); setShown(false); void navigate(routeOf(r.resource, r.id)); } }}>
        <label className="sr-only" htmlFor="buscar">Buscar por nombre, NIT, valor, factura, muestra o proyecto</label>
        <input ref={input} id="buscar" type="search" enterKeyHint="search" autoComplete="off" placeholder="Buscar" value={text} onChange={(e) => setText(e.target.value)} />
      </form>
      {open && (
        <div className="search-pop">
          <p className="small" role="status">{found.isFetching && !found.data ? "Buscando" : found.data?.results.length ? `${found.data.results.length} resultados` : "No encontramos nada que puedas ver con esas palabras."}</p>
          <ul>{found.data?.results.map((r) => <li key={r.resource + r.id}><Link to={routeOf(r.resource, r.id)} onClick={() => { setText(""); setShown(false); }}>{r.label}<span className="small">{r.kind}</span></Link></li>)}</ul>
        </div>
      )}
      <button type="button" className="btn quiet search-close" onClick={() => { setText(""); setShown(false); }}>Cerrar</button>
    </div>
    </>
  );
}

const FREQUENT = ["parties", "projects", "claims", "lab-orders", "lab-quotes", "opportunities", "invoices", "bills", "expenses", "time-entries"];
function CreateMenu({ onClose }: { onClose: () => void }) {
  const { meta, can, refresh } = useApp();
  const navigate = useNavigate();
  const [resource, setResource] = useState("");
  if (resource) return <CreateDialog resource={resource} onClose={onClose} onCreated={(r) => { void refresh(); void navigate(routeOf(resource, r.id)); }} />;
  const items = FREQUENT.filter((r) => meta.resources[r]?.can_create);
  return (
    <Dialog title="¿Qué quieres crear?" onClose={onClose}>
      <div className="choices compact">
        {can("document.import") && <LinkButton to="/pendientes?subir=1" kind="primary" onClick={onClose}>Registrar un gasto desde su factura</LinkButton>}
        {can("payment.prepare") && <LinkButton to="/dinero/por-pagar?preparar=1" onClick={onClose}>Preparar un pago</LinkButton>}
        {can("bank.import") && <LinkButton to="/dinero/bancos?subir=1" onClick={onClose}>Subir extracto del banco</LinkButton>}
        {items.map((r) => <Button key={r} onClick={() => setResource(r)}>{capital(meta.resources[r]!.singular)}</Button>)}
      </div>
      {!items.length && !can("document.import") && <p>Tu perfil solo consulta. Pide el permiso a quien administra las personas de tu empresa.</p>}
    </Dialog>
  );
}
const capital = (s: string) => s[0]!.toUpperCase() + s.slice(1);

export function NotFound() {
  return <><PageHead title="No encontramos esta página" lead="El enlace puede haber cambiado. Tus datos siguen en su lugar." /><LinkButton kind="primary" to="/hoy">Ir a Hoy</LinkButton></>;
}
