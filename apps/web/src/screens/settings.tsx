import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { z } from "zod";
import { send, session as sessionApi } from "../api";
import { useApp, useData, useSubmit } from "../app";
import { day, moment, money, plural } from "../format";
import type { Field, Page } from "../types";
import { Button, Dialog, Empty, Facts, Loaded, Notice, PageHead, Problem, Section, Status, Table, announce } from "../ui/base";
import { FieldShell, RecordForm } from "../ui/form";
import { Pager, describe } from "../ui/records";
import { RecoveryCode, SecretForm } from "./access";
import { Directory } from "./money";
import { Link, useSearchParams } from "react-router";

const MORE = [{ to: "/mas", label: "Más" }];
const f = (key: string, label: string, type: Field["type"], required = false, more: Partial<Field> = {}): Field => ({ key, label, type, required, editable: true, help: "", ...more });

export function More() {
  const { meta, can, session } = useApp();
  const links = (items: [string, string, string, boolean?][]) => <ul className="directory">{items.filter((i) => i[3] !== false).map(([to, l, t]) => <li key={to}><Link to={to}>{l}</Link><p className="small">{t}</p></li>)}</ul>;
  const has = (...r: string[]) => r.some((x) => meta.resources[x]);
  return (
    <>
      <PageHead title="Más" lead="Lo que usas de vez en cuando." />
      <Section title="Cada mes">{links([
        ["/dinero", "Dinero", "Por cobrar, por pagar, bancos y pagos.", has("invoices", "bills")],
        ["/informes", "Informes", "Resultados, márgenes, caja e impuestos.", can("report.read")],
        ["/cierre", "Cierre del mes", "Revisar por etapas y proteger el mes.", has("periods") && can("report.read")],
        ["/nomina", "Nómina", "Novedades, simulación y aprobación.", has("payroll-runs")],
        ["/impuestos", "Impuestos y plazos", "Papeles de trabajo, fechas y soportes.", has("obligations")],
        ["/libros", "Libros", "Asientos, cuentas y ajustes.", has("entries")],
        ["/automatizaciones", "Automatizaciones", "Reglas que preparan trabajo por ti."],
        ["/preguntar", "Preguntar por tus cifras", "Respuestas calculadas con tus registros."],
      ])}</Section>
      <Section title="Personas y cosas"><Directory items={[
        ["parties", "/r/parties", "Clientes, proveedores y otras personas con las que trabajas."], ["items", "/r/items", "Reactivos, patrones y materiales."], ["lots", "/r/lots", "Existencias con lote y vencimiento."],
        ["stock-counts", "/r/stock-counts", "Conteos físicos y sus diferencias."], ["equipment", "/r/equipment", "Equipos, responsable y ubicación."], ["maintenance", "/r/maintenance", "Calibraciones, mantenimientos y auditorías."],
        ["waste", "/r/waste", "Residuos entregados y sus certificados."], ["cost-centers", "/r/cost-centers", "Áreas de la empresa que asumen costos."], ["imports", "/r/imports", "Archivos importados y cómo deshacerlos."],
      ]} /></Section>
      <Section title="Ajustes y seguridad">{links([
        ["/ajustes/empresa", "Tu empresa", "Datos, responsabilidades fiscales y límites de aprobación."],
        ["/ajustes/personas", "Personas y tu cuenta", "Quién entra, qué puede hacer y tu contraseña."],
        ["/ajustes/copias", "Copias de seguridad", "Crear, comprobar y restaurar.", can("backup.run")],
        ["/ajustes/asistentes", "ChatGPT y Claude", "Trabaja con Cauce desde una conversación.", Boolean(session.assistants)],
        ["/ajustes/sistema", "Conexiones y diagnóstico", "Estado del programa, historial y exportaciones."],
      ])}</Section>
    </>
  );
}

// --- Company ---------------------------------------------------------------------------------------------------------------------
const YES = [["yes", "Sí"], ["no", "No"], ["unknown", "Todavía no sé"]] as const;
const FISCAL: [string, string, string, (readonly (readonly [string, string])[])?][] = [
  ["regime", "Régimen de renta", "Está en el RUT, en responsabilidades.", [["ordinary", "Ordinario"], ["simple", "Régimen simple"], ["special", "Especial"], ["unknown", "Todavía no sé"]]],
  ["vat", "¿Es responsable de IVA?", "En el RUT aparece como responsabilidad 48."],
  ["vat_period", "¿Cada cuánto declara IVA?", "Depende de los ingresos del año anterior.", [["bimonthly", "Cada dos meses"], ["quarterly", "Cada cuatro meses"], ["unknown", "Todavía no sé"]]],
  ["withholding_agent", "¿Practica retenciones en la fuente?", "Es descontar una parte del pago al proveedor y girarla a la DIAN."],
  ["self_withholding", "¿Es autorretenedor?", "Lo autoriza una resolución de la DIAN."],
  ["large_taxpayer", "¿Es gran contribuyente?", "Lo define la DIAN por resolución."],
  ["accounting_group", "Grupo contable", "Define qué normas contables aplica.", [["group1", "Grupo 1"], ["group2", "Grupo 2, pymes"], ["group3", "Grupo 3, microempresas"], ["unknown", "Todavía no sé"]]],
  ["statutory_auditor", "¿Tiene revisor fiscal?", ""],
  ["beneficial_owners", "¿Reportó sus beneficiarios finales?", "Las personas que controlan la empresa."],
  ["foreign_assets", "¿Tiene bienes en el exterior?", ""],
  ["exchange", "¿Hace operaciones en otra moneda?", ""],
  ["group_control", "¿Controla otras empresas?", ""],
  ["environmental", "¿Debe estar en un registro ambiental?", ""],
  ["compliance_program", "¿Debe tener programa de cumplimiento?", "Sobre lavado de activos o transparencia."],
  ["policies_approved", "¿Aprobó sus políticas contables?", ""],
  ["opening_reviewed", "¿Revisó los saldos iniciales?", ""],
  ["legal_representative", "¿El representante legal está actualizado?", ""],
  ["chamber_certificate", "¿Tiene un certificado de Cámara reciente?", ""],
  ["access_reviewed", "¿Revisó firmas, permisos y suplencias?", ""],
  ["archive_policy", "¿Tiene política de archivo?", ""],
];

export function CompanySettings() {
  const { meta, api, can, refresh } = useApp();
  const client = useQueryClient();
  const org = meta.org;
  const profile = org.fiscal_profile as unknown as Record<string, { value: string; confirmed_by?: string; confirmed_at?: string }>;
  const known = (k: string) => profile[k]?.value ?? "unknown";
  const save = async (body: object, key: string) => { await api.act("profile", { version: org.version, ...body }, { key }); await refresh(); await client.invalidateQueries({ queryKey: ["session"] }); announce("Cambios guardados."); };
  if (!can("org.write"))
    return <><PageHead title="Tu empresa" back={MORE} /><Facts items={[["Nombre", org.name], ["NIT", org.nit || "Sin dato"], ["Municipio", org.municipality || "Sin dato"]]} /><p className="small">Solo quien administra la empresa puede cambiar estos datos.</p></>;
  const unknown = FISCAL.filter(([k]) => known(k) === "unknown").length;
  return (
    <>
      <PageHead title="Tu empresa" lead="Con estos datos Cauce decide qué tareas y cálculos te sirven." back={MORE} />
      <Section title="Datos básicos">
        <RecordForm key={`b${org.version}`} submit="Guardar datos" initial={{ ...org }} fields={[f("name", "Nombre de la empresa", "text", true), f("legal_name", "Razón social", "text", true, { help: "Como aparece en la Cámara de Comercio." }), f("nit", "NIT, sin dígito de verificación", "text", true), f("municipality", "Municipio principal", "text", true)]} onSubmit={save} />
      </Section>
      <Section title="Líneas de trabajo"><Lines onSave={(lines) => save({ lines }, crypto.randomUUID())} /></Section>
      <Section title="Responsabilidades fiscales" note={unknown ? `${plural(unknown, "dato por confirmar", "datos por confirmar")}. Puedes trabajar en borradores mientras tanto. «Todavía no sé» es una respuesta válida.` : "Todo confirmado."}>
        <RecordForm key={`f${org.version}`} submit="Guardar responsabilidades" initial={Object.fromEntries(FISCAL.map(([k]) => [k, known(k)]))}
          fields={FISCAL.map(([k, l, h, o]) => f(k, l, "choice", true, { help: [h, profile[k]?.confirmed_by && known(k) !== "unknown" ? `Lo confirmó ${profile[k]!.confirmed_by}, ${day(profile[k]!.confirmed_at)}.` : ""].filter(Boolean).join(" "), choices: (o ?? YES).map(([value, label]) => ({ value, label })) }))}
          onSubmit={async (v, key) => { const changed = Object.fromEntries(Object.entries(v).filter(([k, x]) => x !== known(k))); if (Object.keys(changed).length) await save({ fiscal: changed }, key); else announce("No había cambios."); }} />
      </Section>
      <Section title="Límites de aprobación" note="Quien prepara un pago nunca puede aprobarlo.">
        <RecordForm key={`p${org.version}`} submit="Guardar límites" initial={{ ...org.policies }} fields={[
          f("second_approval_over", "Pedir dos aprobaciones desde este valor", "money"), f("daily_payment_limit", "Máximo de pagos por día", "money"), f("payment_reserve", "Dinero que no se debe tocar", "money", false, { help: "Avisamos si un pago deja la cuenta por debajo." }),
          f("double_check_new_beneficiary", "Pedir dos aprobaciones en el primer pago a una cuenta nueva", "boolean"),
        ]} onSubmit={async (v, key) => save({ policies: v }, key)} />
      </Section>
    </>
  );
}
function Lines({ onSave }: { onSave: (lines: string[]) => Promise<void> }) {
  const { meta } = useApp();
  const [lines, setLines] = useState(meta.org.lines);
  const submit = useSubmit();
  return (
    <>
      <Problem error={submit.error} />
      <div className="options">{Object.entries(meta.lines).map(([k, l]) => <label key={k} className="option"><input type="checkbox" checked={lines.includes(k)} onChange={(e) => setLines(e.target.checked ? [...lines, k] : lines.filter((x) => x !== k))} />{l}</label>)}</div>
      <div className="form-foot"><Button busy={submit.busy} disabled={!lines.length || lines.slice().sort().join() === meta.org.lines.slice().sort().join()} onClick={() => void submit.run(lines, () => onSave(lines))}>Guardar líneas</Button></div>
    </>
  );
}

// --- People ------------------------------------------------------------------------------------------------------------------------
const CAPS: Record<string, string> = {
  "audit.read": "Ver el historial completo", "backup.run": "Hacer copias", "bank.import": "Subir extractos", "bank.match": "Cruzar movimientos del banco", "bank.read": "Ver bancos", "bank_account.change": "Cambiar cuentas de banco",
  "bill.post": "Aprobar gastos", "bill.read": "Ver gastos", "bill.write": "Registrar gastos", "claim.approve": "Aprobar actas y horas", "contract.approve": "Aprobar ofertas y contratos", "delegation.write": "Dejar suplencias", "document.import": "Subir documentos",
  "document.read": "Ver documentos", "document.review": "Revisar documentos", "equipment.read": "Ver equipos", "equipment.write": "Registrar equipos", "expense.approve": "Aprobar gastos menores", "expense.read": "Ver gastos menores", "expense.write": "Registrar gastos menores",
  "invoice.post": "Contabilizar facturas de venta", "invoice.read": "Ver facturas de venta", "invoice.write": "Preparar facturas de venta", "lab.allocate": "Repartir costos del laboratorio", "lab.commercial": "Cotizar y decidir cobros del laboratorio", "lab.read": "Ver laboratorio",
  "lab.release": "Autorizar informes de laboratorio", "lab.write": "Registrar órdenes y muestras", "ledger.read": "Ver libros", "ledger.reverse": "Reversar asientos", "ledger.write": "Registrar ajustes contables", "member.write": "Administrar personas", "opportunity.write": "Preparar ofertas",
  "org.write": "Cambiar datos de la empresa", "party.read": "Ver terceros", "party.write": "Registrar terceros", "payment.approve": "Aprobar pagos", "payment.execute": "Registrar pagos enviados", "payment.prepare": "Preparar pagos", "payment.read": "Ver pagos", "payroll.approve": "Aprobar nómina",
  "payroll.export": "Exportar nómina", "payroll.post": "Contabilizar nómina", "payroll.read": "Ver nómina", "payroll.write": "Preparar nómina", "period.approve": "Aprobar etapas del cierre", "period.close": "Cerrar el mes", "period.reopen": "Reabrir el mes", "project.all": "Ver todos los proyectos",
  "project.read": "Ver proyectos", "project.write": "Editar proyectos", "report.export": "Exportar informes", "report.read": "Ver informes", "rule.write": "Crear automatizaciones", "stock.read": "Ver inventario", "stock.write": "Registrar inventario", "task.read": "Ver tareas", "task.resolve": "Resolver tareas",
  "tax.read": "Ver impuestos", "tax.verify": "Validar reglas de impuestos", "tax.write": "Preparar impuestos",
};
interface Person { id: string; user: number; name: string; username: string; roles: string[]; active: boolean; last_login: string | null; grants: { capability: string; allow: boolean; max_amount: string | null }[] }
interface Deleg { id: string; giver: string; receiver: string; capability: string; start: string; end: string; max_amount: string | null; revoked: boolean }

export function People() {
  const { meta, can, api, refresh } = useApp();
  const people = useData<{ results: Person[]; delegations?: Deleg[]; role_capabilities?: Record<string, string[]> }>("members");
  const [editing, setEditing] = useState<Person | "new" | null>(null);
  const [lending, setLending] = useState(false);
  const submit = useSubmit();
  const real = meta.org.mode === "real";
  return (
    <>
      <PageHead title="Personas y tu cuenta" lead="Cada persona entra con su propio usuario y solo ve lo que necesita." back={MORE}>
        {can("member.write") && real && <Button kind="primary" onClick={() => setEditing("new")}>Agregar una persona</Button>}
      </PageHead>
      <Loaded query={people} what="las personas">{(d) => (
        <>
          <Section title="Quién entra" note={real ? undefined : "En la práctica, cada persona es un personaje. Cámbialo arriba con «Ver como»."}>
            <Table caption="Personas" rows={d.results} id={(p) => p.id} columns={[
              { key: "n", label: "Nombre", render: (p) => <>{p.name}{p.username && <span className="small"> {p.username}</span>}</> },
              { key: "r", label: "Perfiles", render: (p) => p.roles.map((r) => meta.roles[r] ?? r).join(", ") },
              { key: "a", label: "Acceso", render: (p) => <Status value={p.active ? "active" : "blocked"} label={p.active ? "Puede entrar" : "Sin acceso"} /> },
              { key: "l", label: "Última entrada", render: (p) => moment(p.last_login) },
            ]} action={can("member.write") && real ? (p) => <Button onClick={() => setEditing(p)}>Cambiar<span className="sr-only"> a {p.name}</span></Button> : undefined} />
          </Section>
          {(can("delegation.write") || d.delegations) && (
            <Section title="Suplencias" note="Presta un permiso por unos días, con fecha final. No sirve para aprobar tu propio trabajo." action={<Button onClick={() => setLending(true)}>Dejar una suplencia</Button>}>
              <Problem error={submit.error} />
              {d.delegations?.filter((x) => !x.revoked).length ? <ul className="plain-list">{d.delegations.filter((x) => !x.revoked).map((x) => <li key={x.id}><span>{x.giver} prestó «{CAPS[x.capability] ?? x.capability}» a {x.receiver}, del {day(x.start)} al {day(x.end)}{x.max_amount && `, hasta ${money(x.max_amount)}`}</span><Button kind="quiet" onClick={() => void submit.run(x.id, (key) => api.act("delegations/revoke", { id: x.id }, { key }))}>Terminar</Button></li>)}</ul> : <p className="small">No hay suplencias vigentes.</p>}
            </Section>
          )}
        </>
      )}</Loaded>
      <MyAccount />
      {editing && people.data && <PersonDialog person={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {lending && people.data && (
        <Dialog title="Dejar una suplencia" onClose={() => setLending(false)}>
          <RecordForm submit="Dejar la suplencia" onCancel={() => setLending(false)} fields={[
            f("receiver", "Quién te reemplaza", "choice", true, { choices: people.data.results.filter((p) => p.id !== meta.me.membership && p.active).map((p) => ({ value: p.id, label: p.name })).concat([{ value: "", label: "" }]) }),
            f("capability", "Qué permiso le prestas", "choice", true, { choices: meta.me.caps.filter((c) => /approve|post|close|reopen|execute|prepare|release/.test(c)).map((c) => ({ value: c, label: CAPS[c] ?? c })) }),
            f("max_amount", "Hasta qué valor", "money"), f("start", "Desde", "date", true), f("end", "Hasta", "date", true),
          ]} onSubmit={async (v, key) => { await api.act("delegations", v, { key }); await refresh(); announce("Suplencia registrada."); setLending(false); }} />
        </Dialog>
      )}
    </>
  );
}

function PersonDialog({ person, onClose }: { person: Person | null; onClose: () => void }) {
  const { meta, api, refresh } = useApp();
  const [roles, setRoles] = useState<string[]>(person?.roles ?? []);
  const [active, setActive] = useState(person?.active ?? true);
  const [grants, setGrants] = useState(person?.grants ?? []);
  const [name, setName] = useState(person?.name ?? ""), [username, setUser] = useState(""), [password, setPassword] = useState("");
  const submit = useSubmit();
  const e = submit.error?.fields ?? {};
  const body = { ...(person ? { membership: person.id } : { username }), display_name: name, ...(password ? { password } : {}), roles, active, grants: grants.filter((g) => g.capability).map((g) => ({ capability: g.capability, allow: g.allow, max_amount: g.max_amount || null })) };
  return (
    <Dialog title={person ? `Permisos de ${person.name}` : "Agregar una persona"} wide onClose={onClose}>
      <Problem error={submit.error} />
      <form className="form" noValidate onSubmit={(ev) => { ev.preventDefault(); void submit.run(body, (key) => api.act("members/save", body, { key })).then(async (r) => { if (r) { await refresh(); announce("Persona guardada."); onClose(); } }); }}>
        <div className="fields">
          <FieldShell id="p-nombre" label="Nombre" required error={e["display_name"]}><input id="p-nombre" value={name} onChange={(x) => setName(x.target.value)} /></FieldShell>
          {!person && <FieldShell id="p-usuario" label="Usuario" required error={e["username"]}><input id="p-usuario" value={username} autoComplete="off" onChange={(x) => setUser(x.target.value)} /></FieldShell>}
          <FieldShell id="p-clave" label={person ? "Contraseña nueva" : "Contraseña inicial"} required={!person} help="Mínimo 12 caracteres. Entrégala en persona." error={e["password"]}><input id="p-clave" type="password" autoComplete="new-password" value={password} onChange={(x) => setPassword(x.target.value)} /></FieldShell>
        </div>
        <fieldset className="field"><legend>Perfiles</legend><div className="options">{Object.entries(meta.roles).map(([k, l]) => <label key={k} className="option"><input type="checkbox" checked={roles.includes(k)} onChange={(x) => setRoles(x.target.checked ? [...roles, k] : roles.filter((r) => r !== k))} />{l}</label>)}</div></fieldset>
        <details open={grants.length > 0}><summary>Ajustar permisos uno por uno</summary>
          {grants.map((g, i) => (
            <div key={i} className="row-edit" role="group" aria-label={`Permiso ${i + 1}`}>
              <FieldShell id={`g-${i}`} label="Permiso" required><select id={`g-${i}`} value={g.capability} onChange={(x) => setGrants(grants.map((y, n) => (n === i ? { ...y, capability: x.target.value } : y)))}><option value="">Elige</option>{Object.entries(CAPS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></FieldShell>
              <FieldShell id={`ga-${i}`} label="Decisión" required><select id={`ga-${i}`} value={g.allow ? "si" : "no"} onChange={(x) => setGrants(grants.map((y, n) => (n === i ? { ...y, allow: x.target.value === "si" } : y)))}><option value="si">Permitir</option><option value="no">Quitar</option></select></FieldShell>
              <FieldShell id={`gm-${i}`} label="Hasta qué valor"><input id={`gm-${i}`} inputMode="numeric" value={g.max_amount ?? ""} onChange={(x) => setGrants(grants.map((y, n) => (n === i ? { ...y, max_amount: x.target.value.replace(/\D/g, "") } : y)))} /></FieldShell>
              <Button kind="quiet" onClick={() => setGrants(grants.filter((_, n) => n !== i))}>Quitar</Button>
            </div>
          ))}
          <Button onClick={() => setGrants([...grants, { capability: "", allow: true, max_amount: null }])}>Agregar permiso</Button>
        </details>
        <label className="option"><input type="checkbox" checked={active} onChange={(x) => setActive(x.target.checked)} />Puede entrar a la empresa</label>
        <div className="form-foot"><button className="btn primary" disabled={submit.busy || !roles.length || !name || (!person && (!username || !password))}>{submit.busy ? "Guardando…" : "Guardar persona"}</button><Button kind="quiet" onClick={onClose}>Cancelar</Button></div>
      </form>
    </Dialog>
  );
}

interface Leaving { close: string[]; stay: string[]; blocked: string[] }

function MyAccount() {
  const { session } = useApp();
  const client = useQueryClient();
  const [open, setOpen] = useState<"" | "password" | "code">("");
  const [leaving, setLeaving] = useState<Leaving | null>(null);
  const [code, setCode] = useState("");
  const [others, setOthers] = useState<number | null>(null);
  return (
    <Section title="Tu cuenta">
      <Facts items={[["Nombre", session.user?.name], ["Usuario", session.user?.username], ["Se cierra sola", `Después de ${session.idle_minutes} minutos sin uso`]]} />
      <div className="actions">
        <Button onClick={() => setOpen("password")}>Cambiar mi contraseña</Button>
        <Button onClick={() => void sessionApi.account({ new_recovery_code: true }).then((s) => { setCode(s.recovery_code ?? ""); setOpen("code"); }, () => {})}>Crear otro código de recuperación</Button>
        <Button onClick={() => void send<{ closed: number }>("DELETE", "session/others").then((r) => setOthers(r.closed))}>Cerrar mis otras sesiones</Button>
        {session.demo && !session.visitor && <Button onClick={() => void send<Leaving>("GET", "session/account").then(setLeaving)}>Borrar mi cuenta…</Button>}
      </div>
      {others !== null && <p role="status">{others ? `Se cerraron ${plural(others, "sesión", "sesiones")}.` : "No había otras sesiones abiertas."}</p>}
      {open === "password" && <Dialog title="Cambiar mi contraseña" onClose={() => setOpen("")}><SecretForm submit="Cambiar contraseña" schema={z.object({ password: z.string().min(12, "Usa al menos 12 caracteres.") })} specs={[{ name: "password", label: "Contraseña nueva", help: "Mínimo 12 caracteres.", type: "password", auto: "new-password" }]} onSubmit={async (v) => { client.setQueryData(["session"], await sessionApi.account(v)); announce("Contraseña cambiada. Cerramos tus otras sesiones."); setOpen(""); }} /></Dialog>}
      {open === "code" && code && <Dialog title="Tu nuevo código" onClose={() => setOpen("")}><RecoveryCode code={code} onDone={() => { setCode(""); setOpen(""); }} /></Dialog>}
      {leaving && (
        <Dialog title="Borrar mi cuenta" onClose={() => setLeaving(null)}>
          {leaving.blocked.length ? (
            <Notice tone="warn" title={`Nadie más administra los accesos de ${leaving.blocked.join(", ")}`}>Dale ese permiso a otra persona en Personas y permisos, o retira a las demás. Después podrás borrar tu cuenta.</Notice>
          ) : (
            <>
              <p><strong>No se puede deshacer.</strong> Si necesitas tus datos, <Link to="/ajustes/sistema">descárgalos antes</Link>.</p>
              <ul>
                {leaving.close.length > 0 && <li>Se borran con todos sus documentos: {leaving.close.join(", ")}.</li>}
                {leaving.stay.length > 0 && <li>Siguen con las demás personas: {leaving.stay.join(", ")}. Su historial conserva tu nombre en lo que hiciste.</li>}
                <li>Las copias de seguridad del servicio tardan unos 14 días en olvidar tus datos.</li>
              </ul>
              <SecretForm danger submit="Borrar mi cuenta para siempre" schema={z.object({ password: z.string().min(1, "Escribe tu contraseña.") })} specs={[{ name: "password", label: "Tu contraseña", type: "password", auto: "current-password" }]}
                onSubmit={async (v) => { await send("DELETE", "session/account", v); client.clear(); window.location.assign("/"); }} />
            </>
          )}
        </Dialog>
      )}
    </Section>
  );
}

// --- Copies ---------------------------------------------------------------------------------------------------------------------------
interface Copy { name: string; path: string; at: string; size?: number; same_disk: boolean; verified?: string | boolean | null; note?: string; exists: boolean }
interface Copies { results: Copy[]; folder: string; paused: boolean; schedule: { days: number; folder: string; error?: string } | null }
interface Facts_ { facts?: Record<string, unknown>; restored?: boolean; safety_copy?: string }

export function Backups() {
  const { can, refresh } = useApp();
  const client = useQueryClient();
  const [data, setData] = useState<Copies | null>(null);
  const [failed, setFailed] = useState<Error | null>(null);
  const [asked, setAsked] = useState(false);
  const [making, setMaking] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [days, setDays] = useState(7);
  const [using, setUsing] = useState<{ copy?: Copy; check: boolean } | null>(null);
  const [result, setResult] = useState<Facts_ | null>(null);
  const load = () => send<Copies>("GET", "backups").then(setData, setFailed);
  if (!asked) { setAsked(true); void load(); }
  if (!can("backup.run")) return <><PageHead title="Copias de seguridad" back={MORE} /><Notice tone="warn" title="Tu perfil no puede manejar copias">Pide el permiso a quien administra las personas de tu empresa.</Notice></>;
  const last = data?.results[0];
  return (
    <>
      <PageHead title="Copias de seguridad" lead="Una copia guarda tus datos y tus archivos, protegidos con una clave que solo tú conoces." back={MORE}><Button kind="primary" onClick={() => setMaking(true)}>Crear una copia</Button></PageHead>
      {failed && <Notice tone="error">{failed.message}</Notice>}
      {data?.paused && <Notice tone="warn" title="Las salidas están en pausa" action={<Button onClick={() => void send("POST", "backups/resume", {}).then(load)}>Reanudar</Button>}>Acabas de restaurar una copia. Revisa que todo esté bien antes de reanudar envíos y reglas externas.</Notice>}
      {result && <Notice tone="good" live title={result.restored ? "Copia restaurada" : "La copia está completa y se puede usar"}>{Object.entries(result.facts ?? {}).filter(([, v]) => typeof v !== "object").map(([k, v]) => `${COUNT[k] ?? k}: ${v}`).join(". ")}</Notice>}
      {data && (
        <>
          {last ? last.same_disk && <Notice tone="warn">Tu última copia está en este mismo equipo. Guarda otra en un disco externo por si el equipo falla.</Notice> : <Empty title="Todavía no hay copias."><Button kind="primary" onClick={() => setMaking(true)}>Crear la primera</Button></Empty>}
          {data.results.length > 0 && <Section title="Tus copias" note={`Carpeta: ${data.folder}`}>
            <Table caption="Copias" rows={data.results} id={(c) => c.path} columns={[
              { key: "n", label: "Copia", render: (c) => <>{moment(c.at)}<br /><span className="small">{c.name}</span></> },
              { key: "o", label: "Nota", render: (c) => c.note || "Manual" },
              { key: "d", label: "Dónde está", render: (c) => !c.exists ? "Ya no está en su carpeta" : c.same_disk ? "En este equipo" : "En otro disco" },
            ]} action={(c) => c.exists && <><Button onClick={() => setUsing({ copy: c, check: true })}>Comprobar</Button><a className="btn plain" href={`/api/v1/backups/file/${encodeURIComponent(c.name)}`} download>Descargar</a><Button onClick={() => setUsing({ copy: c, check: false })}>Restaurar</Button></>} />
          </Section>}
          <Section title="Copia automática" note="Se hace mientras Cauce está abierto. Conservamos las ocho más recientes.">
            {data.schedule?.error && <Notice tone="warn" title="La última copia automática falló">{data.schedule.error}</Notice>}
            <p>{data.schedule ? `${data.schedule.days === 1 ? "Cada día" : "Cada semana"}, en ${data.schedule.folder || data.folder}.` : "Apagada."}</p>
            <div className="actions"><Button onClick={() => setPlanning(true)}>{data.schedule ? "Cambiar" : "Programar copias"}</Button>
              {data.schedule && <Button kind="quiet" onClick={() => void send("POST", "backups/schedule", { days: 0 }).then(load, setFailed)}>Apagar</Button>}</div>
          </Section>
          <Section title="Restaurar desde un archivo" note="Sirve para pasar a otro equipo. Antes de restaurar guardamos lo que hay ahora."><Button onClick={() => setUsing({ check: false })}>Elegir una copia</Button></Section>
        </>
      )}
      {making && (
        <Dialog title="Crear una copia" onClose={() => setMaking(false)}>
          <p>Sin la clave nadie podrá abrir la copia, ni siquiera tú. Guárdala aparte.</p>
          <SecretForm submit="Crear la copia" schema={z.object({ password: z.string().min(12, "Usa al menos 12 caracteres."), again: z.string(), folder: z.string() }).refine((v) => v.password === v.again, { path: ["again"], message: "Las dos claves no coinciden." })}
            specs={[{ name: "password", label: "Clave de la copia", type: "password", auto: "new-password" }, { name: "again", label: "Escríbela otra vez", type: "password", auto: "new-password" }, { name: "folder", label: "Carpeta (opcional)", help: "Por ejemplo, la ruta de un disco externo." }]}
            onSubmit={async (v) => { await send("POST", "backups", { password: v["password"], folder: v["folder"] }); await load(); void refresh(); announce("Copia creada y comprobada."); setMaking(false); }} />
        </Dialog>
      )}
      {planning && (
        <Dialog title="Programar copias" onClose={() => setPlanning(false)}>
          <p>Al guardar hacemos la primera. Guarda la clave fuera de este equipo: sin ella no se abren las copias.</p>
          <div className="field"><label htmlFor="cada">Cada cuánto</label><select id="cada" value={days} onChange={(e) => setDays(Number(e.target.value))}><option value={7}>Cada semana</option><option value={1}>Cada día</option></select></div>
          <SecretForm submit="Programar" schema={z.object({ password: z.string().min(12, "Usa al menos 12 caracteres."), again: z.string(), folder: z.string() }).refine((v) => v.password === v.again, { path: ["again"], message: "Las dos claves no coinciden." })}
            specs={[{ name: "password", label: "Clave de las copias", type: "password", auto: "new-password" }, { name: "again", label: "Escríbela otra vez", type: "password", auto: "new-password" }, { name: "folder", label: "Carpeta (opcional)", help: "Mejor en otro disco." }]}
            onSubmit={async (v) => { await send("POST", "backups/schedule", { days, password: v["password"], folder: v["folder"] }); await load(); announce("Copias programadas. La primera ya está hecha."); setPlanning(false); }} />
        </Dialog>
      )}
      {using && <UseCopy use={using} onClose={() => setUsing(null)} onDone={(r) => { setResult(r); setUsing(null); void load(); if (r.restored) void client.invalidateQueries(); }} />}
    </>
  );
}
const COUNT: Record<string, string> = { users: "Personas", companies: "Empresas", organizations: "Empresas", documents: "Documentos", bills: "Gastos", invoices: "Facturas", entries: "Asientos", files: "Archivos", debits: "Suma de débitos", credits: "Suma de créditos", at: "Fecha", version: "Versión" };

function UseCopy({ use, onClose, onDone }: { use: { copy?: Copy; check: boolean }; onClose: () => void; onDone: (r: Facts_) => void }) {
  const [file, setFile] = useState<File | null>(null);
  return (
    <Dialog title={use.check ? "Comprobar la copia" : "Restaurar una copia"} onClose={onClose}>
      {use.check ? <p>La abrimos aparte y revisamos que esté completa. Tus datos no cambian.</p> : <Notice tone="warn" title="Esto reemplaza todos los datos actuales">Vuelves al momento de la copia. Lo registrado después no aparecerá. Antes guardamos otra copia de lo que hay ahora, con la misma clave.</Notice>}
      {use.copy ? <p>Copia del {moment(use.copy.at)}.</p> : <div className="field"><label htmlFor="copia">Archivo de la copia</label><input id="copia" type="file" accept=".cauce" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></div>}
      <SecretForm submit={use.check ? "Comprobar" : "Restaurar esta copia"} schema={z.object({ password: z.string().min(1, "Escribe la clave de la copia.") })} specs={[{ name: "password", label: "Clave de la copia", type: "password", auto: "off" }]}
        onSubmit={async (v) => { const form = new FormData(); form.set("password", v["password"]!); form.set("only_check", String(use.check)); if (use.copy) form.set("name", use.copy.name); else if (file) form.set("file", file); onDone(await send<Facts_>("POST", "backups/restore", form)); }}>
        <Button kind="quiet" onClick={onClose}>Cancelar</Button>
      </SecretForm>
    </Dialog>
  );
}

// --- System ------------------------------------------------------------------------------------------------------------------------------
interface Integration { name: string; provider: string; mode: string; capabilities: string[]; requirements: string; limitations: string; last_tested: string }
interface Diagnosis { version: string; system: string; database: string; data_folder: string; ocr: boolean; checks: { name: string; ok: boolean; detail: string }[]; ok: boolean }
interface Event { id: number; at: string; actor: string; role: string; operation: string; reason: string }

export function SystemPage() {
  const { api, can, meta, refresh } = useApp();
  const [params, setParams] = useSearchParams();
  const page = params.get("page") ?? "1";
  const links = useData<{ results: Integration[]; paused: boolean }>("integrations");
  const jobs = useData<{ queued: number; failed: { id: number; kind: string; error: string; at?: string }[] }>("system/jobs");
  const events = useData<Page<Event>>(can("audit.read") ? `audit/events?page=${page}` : null);
  const [diag, setDiag] = useState<Diagnosis | null>(null);
  const [error, setError] = useState("");
  const [restarting, setRestarting] = useState(false);
  const submit = useSubmit();
  return (
    <>
      <PageHead title="Conexiones y diagnóstico" back={MORE}>{can("backup.run") && <Button onClick={() => void send<Diagnosis>("GET", "diagnostics").then(setDiag, (e: Error) => setError(e.message))}>Diagnosticar</Button>}</PageHead>
      {error && <Notice tone="error">{error}</Notice>}
      {diag && <Section title={diag.ok ? "Todo funciona" : "Hay algo por atender"} note="Este resultado no incluye datos de tu empresa."><ul className="plain-list">{diag.checks.map((c) => <li key={c.name}><Status value={c.ok ? "ok" : "pending"} label={c.ok ? "Bien" : "Revisar"} /> {c.name} <span className="small">{c.detail}</span></li>)}</ul><Facts items={[["Versión", diag.version], ["Sistema", diag.system], ["Base de datos", diag.database], ["Carpeta de datos", diag.data_folder], ["Lectura de imágenes", diag.ocr ? "Disponible" : "No instalada. Escribe los datos de las fotos a mano."]]} /></Section>}
      <Section title="Conexiones externas" note="Cauce funciona sin internet. Ninguna de estas conexiones envía información a terceros.">
        <Loaded query={links}>{(d) => <>{d.results.map((i) => <div key={i.name} className="deep"><h3>{i.provider}</h3><Facts items={[["Qué puede hacer", i.capabilities.join(", ")], ["Qué necesita", i.requirements], ["Límites", i.limitations], ["Última prueba", i.last_tested]]} /></div>)}</>}</Loaded>
      </Section>
      <Section title="Trabajo en segundo plano" note="Los recordatorios y las reglas corren mientras Cauce está abierto. Al volver a abrirlo se pone al día.">
        <Problem error={submit.error} />
        <Loaded query={jobs}>{(d) => <><p>{d.queued ? `${plural(d.queued, "trabajo en cola", "trabajos en cola")}.` : "Nada en cola."}</p>{d.failed.length > 0 && <ul className="plain-list">{d.failed.map((j) => <li key={j.id}><span>Un trabajo falló varias veces <span className="small">{j.error}</span></span>{can("rule.write") && <Button onClick={() => void submit.run(j.id, (key) => api.act(`system/jobs/${j.id}/retry`, {}, { key }))}>Reintentar</Button>}</li>)}</ul>}</>}</Loaded>
      </Section>
      {can("report.export") && <Section title="Llevarte tu información" note="Incluye los registros que puedes ver y los archivos originales, en formatos abiertos."><div className="actions">
        <ExportAll />{can("audit.read") && <a className="btn plain" download href={`${api.base}export/audit`}>Descargar el historial</a>}</div></Section>}
      {events.data && <Section title="Historial de la empresa"><Table caption="Historial" rows={events.data.results} id={(e) => String(e.id)} columns={[
        { key: "o", label: "Qué pasó", render: (e) => <>{describe(meta, e.operation)}{e.reason && <><br /><span className="small">{e.reason}</span></>}</> }, { key: "q", label: "Quién", render: (e) => e.actor || "Cauce" }, { key: "c", label: "Cuándo", render: (e) => moment(e.at) },
      ]} /><Pager page={events.data} go={(n) => setParams({ page: String(n) }, { replace: true })} noun="historial" /></Section>}
      {meta.org.mode === "practice" && <Section title="Volver a empezar la práctica" note="Solo se reemplazan los datos de práctica. Tu empresa real no se toca."><Button onClick={() => setRestarting(true)}>Reiniciar la práctica</Button></Section>}
      {restarting && <Dialog title="Reiniciar la práctica" onClose={() => setRestarting(false)}><p>Lo que hiciste en Río Claro se borra y vuelve el ejemplo original.</p><Problem error={submit.error} /><div className="form-foot"><Button kind="danger" busy={submit.busy} onClick={() => void submit.run("reiniciar", (key) => api.act("practice/restart", {}, { key })).then((r) => { if (r) { void refresh(); window.location.assign("/hoy"); } })}>Reiniciar la práctica</Button><Button kind="quiet" onClick={() => setRestarting(false)}>Cancelar</Button></div></Dialog>}
    </>
  );
}
function ExportAll() {
  const { api } = useApp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function go() {
    setBusy(true); setError("");
    try {
      const s = await sessionApi.get();
      const r = await fetch(`${api.base}export/everything`, { method: "POST", headers: { "X-CSRFToken": s.csrf } });
      if (!r.ok) throw new Error(((await r.json()) as { message?: string }).message);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob()); a.download = "cauce-datos.zip"; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60_000);
    } catch (e) { setError((e as Error).message || "No se pudo exportar."); } finally { setBusy(false); }
  }
  return <><Button busy={busy} onClick={() => void go()}>Descargar toda la información</Button>{error && <Notice tone="error">{error}</Notice>}</>;
}
