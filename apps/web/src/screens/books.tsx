import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { routeOf, useApp, useData, useSubmit } from "../app";
import { moment, plural } from "../format";
import type { Field, Page, Row } from "../types";
import { Button, Dialog, Empty, LinkButton, Loaded, Notice, PageHead, Problem, Section, Status, announce } from "../ui/base";
import { RecordForm } from "../ui/form";
import { Actions, Plain, RecordList } from "../ui/records";
import { Directory } from "./money";

const MORE = [{ to: "/mas", label: "Más" }];

export function Books() {
  const { can, api, refresh, meta } = useApp();
  const navigate = useNavigate();
  const [writing, setWriting] = useState(false);
  const f = (key: string, label: string, type: Field["type"], required = false, more: Partial<Field> = {}): Field => ({ key, label, type, required, editable: true, help: "", ...more });
  return (
    <>
      <PageHead title="Libros" lead="Cada operación deja aquí su asiento. Los débitos y los créditos siempre suman lo mismo." back={MORE}>
        {can("ledger.write") && <Button kind="primary" onClick={() => setWriting(true)}>Registrar un ajuste contable</Button>}
        <LinkButton to="/informes/trial_balance">Balance de prueba</LinkButton>
      </PageHead>
      <Directory items={[["accounts", "/r/accounts", "Las cuentas que usa tu empresa."], ["accruals", "/r/accruals", "Costos reconocidos antes de recibir la factura."], ["recognitions", "/r/recognitions", "Ingresos reconocidos por avance, con su memoria."], ["fx-rates", "/r/fx-rates", "Tasas de cambio usadas en los registros."], ["corporate-acts", "/r/corporate-acts", "Actas de socios, dividendos y reservas."]]} />
      {meta.resources["entries"] && <Section title="Asientos"><RecordList resource="entries" /></Section>}
      {writing && (
        <Dialog title="Ajuste contable" wide onClose={() => setWriting(false)}>
          <p>Úsalo solo cuando no exista una pantalla para lo que quieres registrar.</p>
          <RecordForm draftKey="ajuste-contable" submit="Registrar el ajuste" onCancel={() => setWriting(false)} fields={[
            f("date", "Fecha", "date", true), f("memo", "Descripción", "text", true), f("reason", "Motivo y soporte", "longtext", true),
            f("lines", "Líneas", "rows", true, { fields: [f("account", "Cuenta", "ref", true, { resource: "accounts" }), f("debit", "Débito", "money"), f("credit", "Crédito", "money"), f("party", "Tercero", "ref", false, { resource: "parties" }), f("project", "Proyecto", "ref", false, { resource: "projects" })] }),
          ]} onSubmit={async (v, key) => { const e = await api.act("ledger/entries", v, { key }); await refresh(); announce("Ajuste registrado."); void navigate(`/r/entries/${e.id}`); }} />
        </Dialog>
      )}
    </>
  );
}

// --- Month end -----------------------------------------------------------------------------------------------------------------
const STEPS: Record<string, [string, string]> = {
  documents: ["Que no falten facturas ni soportes del mes.", "/pendientes?ver=documentos"],
  banks: ["Que cada movimiento del extracto tenga explicación.", "/dinero/bancos"],
  projects: ["Que las actas, horas y costos estén en su proyecto.", "/informes/projects"],
  payroll_taxes: ["Que la nómina esté registrada y los impuestos calculados.", "/impuestos"],
  adjustments: ["Provisiones, depreciación y otros ajustes.", "/libros"],
  reports: ["Que las cifras tengan sentido frente al mes anterior.", "/informes"],
  approve: ["Gerencia confirma y el mes queda protegido.", "/informes/balance_sheet"],
};
interface Check { key: string; title: string; level: "block" | "warn" | string; step: string; examined: number; count: number; total: string | null; findings: { resource: string; id: string; label: string; detail: string; amount: string | null }[] }
interface Preflight { steps: { key: string; title: string; responsible: string; done: { by?: string; at?: string } | string | null }[]; checks: Check[]; snapshots: { number: number; at: string; by: string; digest: string }[] }

export function Closing() {
  const { can, api } = useApp();
  const list = useData<Page>("periods?page_size=36");
  const [chosen, setChosen] = useState("");
  const [opening, setOpening] = useState(false);
  return (
    <>
      <PageHead title="Cierre del mes" lead="Revisa por etapas y aprueba. Después, nadie cambia el mes sin dejar constancia." back={MORE}>
        {can("ledger.write") && <Button onClick={() => setOpening(true)}>Preparar otro mes</Button>}
      </PageHead>
      <Loaded query={list} what="los meses">{(d) => {
        const past = d.results.filter((p) => !future(p));
        const period = d.results.find((p) => p.id === chosen) ?? past.filter((p) => p["status"] === "open").sort((a, b) => order(a) - order(b))[0] ?? d.results[0];
        if (!period) return <Empty title="Todavía no hay meses preparados." />;
        return (
          <>
            <div className="filters"><label className="inline-field"><span>Mes</span><select value={period.id} onChange={(e) => setChosen(e.target.value)}>{d.results.map((p) => <option key={p.id} value={p.id}>{p.label}{p["status"] === "closed" ? " (cerrado)" : ""}</option>)}</select></label></div>
            <Month key={period.id} period={period} />
          </>
        );
      }}</Loaded>
      {opening && <Dialog title="Preparar otro mes" onClose={() => setOpening(false)}><RecordForm submit="Preparar" onCancel={() => setOpening(false)} fields={[{ key: "date", label: "Cualquier día de ese mes", type: "date", required: true, editable: true, help: "" }]} onSubmit={async (v, key) => { await api.act("periods/open", v, { key }); await list.refetch(); setOpening(false); }} /></Dialog>}
    </>
  );
}
const order = (p: Row) => p["year"] * 12 + p["month"];
const future = (p: Row) => order(p) > new Date().getFullYear() * 12 + new Date().getMonth() + 1;

function Month({ period }: { period: Row }) {
  const { api, meta, can } = useApp();
  const flight = useData<Preflight>(`periods/${period.id}/preflight`);
  const submit = useSubmit();
  const open = period["status"] === "open";
  return (
    <Loaded query={flight} what="las revisiones">{(f) => {
      const blocks = f.checks.filter((c) => c.level === "block" && c.count > 0);
      return (
        <>
          <Problem error={submit.error} />
          {!open ? <Notice tone="good" title="El mes ya está cerrado" action={<Actions row={period} resource="periods" />}>Puedes pedir una corrección y conservar el registro original.</Notice>
            : <Notice tone={blocks.length ? "warn" : "good"} live title={blocks.length ? "Todavía no se puede cerrar" : "No hay bloqueos"}>{blocks.length ? `Falta resolver: ${blocks.map((b) => b.title.toLowerCase()).join(", ")}.` : `${f.steps.filter((s) => s.done).length} de ${f.steps.length} etapas revisadas.`}</Notice>}
          <ol className="closing">{f.steps.map((s, i) => {
            const checks = f.checks.filter((c) => c.step === s.key);
            const [text, to] = STEPS[s.key] ?? ["", "/informes"];
            return (
              <li key={s.key} className={s.done ? "done" : ""}>
                <div>
                  <h2>{i + 1}. {s.title}</h2>
                  <p className="small">{text} Responsable: {meta.roles[s.responsible] ?? s.responsible}.{s.done && typeof s.done === "object" && ` Revisado${s.done.by ? ` por ${s.done.by}` : ""}${s.done.at ? `, ${moment(s.done.at)}` : ""}.`}</p>
                  {checks.length > 0 && <ul className="checks">{checks.map((c) => (
                    <li key={c.key}>{c.count === 0 ? <span>{c.title}: sin novedad</span> : (
                      <details><summary><Status value={c.level === "block" ? "blocked" : "pending"} label={c.level === "block" ? "Bloquea" : "Revisar"} /> {c.title}: {plural(c.count, "caso", "casos")}</summary>
                        <ul className="plain-list">{c.findings.slice(0, 20).map((x, n) => <li key={n}>{x.resource && x.id ? <Link to={routeOf(x.resource, x.id)} state={{ from: { to: "/cierre", label: "Cierre del mes" } }}>{x.label}</Link> : x.label} <span className="small">{x.detail}</span></li>)}</ul>
                      </details>)}</li>
                  ))}</ul>}
                </div>
                {s.key !== "approve" && <div className="actions"><LinkButton to={to}>Abrir<span className="sr-only"> {s.title}</span></LinkButton>
                  {!s.done && open && <Button busy={submit.busy} onClick={() => void submit.run([period.id, s.key, period.version], (k) => api.act("periods/{id}/step", { step: s.key }, { on: period, key: k }))}>Marcar como revisado<span className="sr-only">: {s.title}</span></Button>}</div>}
              </li>
            );
          })}</ol>
          {open && can("period.close") && <Actions row={period} resource="periods" primary="periods/{id}/close" hide={["periods/{id}/step"]} />}
          {open && !can("period.close") && <p className="small">El cierre lo aprueba gerencia.</p>}
          {f.snapshots.length > 0 && <Section title="Cierres aprobados"><ul className="plain-list">{f.snapshots.map((s) => <li key={s.number}>Cierre {s.number}, {s.by}, {moment(s.at)} <span className="small">Huella {s.digest}</span></li>)}</ul><Compare id={period.id} /></Section>}
        </>
      );
    }}</Loaded>
  );
}
function Compare({ id }: { id: string }) {
  const [on, setOn] = useState(false);
  const d = useData<{ differences?: { code: string; name: string; approved: string; now: string }[]; changed?: unknown[] } & Record<string, unknown>>(on ? `periods/${id}/snapshot` : null);
  if (!on) return <Button onClick={() => setOn(true)}>Comparar lo aprobado con los libros de hoy</Button>;
  return <Loaded query={d}>{(x) => <Plain value={x} />}</Loaded>;
}

// --- Payroll ---------------------------------------------------------------------------------------------------------------------
export function Payroll() {
  const { meta, can } = useApp();
  if (!meta.resources["payroll-runs"]) return <><PageHead title="Nómina" back={MORE} /><Notice tone="warn" title="Tu perfil no puede ver la nómina">Los salarios solo los ven las personas autorizadas.</Notice></>;
  return (
    <>
      <PageHead title="Nómina" lead="Registra novedades, simula, aprueba y contabiliza. Nada se paga desde aquí." back={MORE} />
      {can("payroll.read") && <Notice tone="warn" title="Valida las reglas antes de usar estos valores">Los ejemplos de práctica no reemplazan la revisión de quien liquida tu nómina.</Notice>}
      <Directory items={[["employees", "/r/employees", "Contratos, salario y centro de costo."], ["payroll-events", "/r/payroll-events", "Horas extra, incapacidades, vacaciones y descuentos."], ["payslips", "/r/payslips", "Desprendible de cada persona."]]} />
      <Section title="Nóminas del periodo"><RecordList resource="payroll-runs" /></Section>
    </>
  );
}

// --- Taxes -------------------------------------------------------------------------------------------------------------------------
export function Taxes() {
  const { meta } = useApp();
  if (!meta.resources["obligations"]) return <><PageHead title="Impuestos y plazos" back={MORE} /><Notice tone="warn" title="Tu perfil no puede ver los impuestos">Pide el permiso a quien administra las personas de tu empresa.</Notice></>;
  return (
    <>
      <PageHead title="Impuestos y plazos" lead="Cauce prepara los papeles de trabajo. Tú presentas en el canal oficial y registras el soporte." back={MORE}>
        <LinkButton to="/pendientes?ver=confirmar">Confirmar qué aplica</LinkButton>
      </PageHead>
      <Section title="Plazos"><RecordList resource="obligations" /></Section>
      <Section title="Papeles de trabajo"><RecordList resource="filings" hideCreate /></Section>
      <Section title="Reglas de cálculo" note="Una regla de ejemplo no sirve para tu empresa. Valídala con su fuente oficial antes de usarla."><RecordList resource="rules" /></Section>
    </>
  );
}
