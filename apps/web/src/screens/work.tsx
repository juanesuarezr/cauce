import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useApp, useData, useSubmit } from "../app";
import { day, decimal, isZero, money, percent, plural } from "../format";
import type { Field, Page, Row } from "../types";
import { Button, Dialog, Facts, LinkButton, Loaded, Money, Notice, PageHead, Problem, Section, Table, announce } from "../ui/base";
import { CreateDialog, RecordForm } from "../ui/form";
import { ActionDialog, Actions, RecordList, RecordPage } from "../ui/records";
import { Directory, Entries } from "./money";

const HOME: [string, string, string][] = [
  ["projects", "/trabajo/proyectos", "Contratos, avance, cobros y costos de cada trabajo."],
  ["claims", "/trabajo/actas", "Lo ejecutado en el periodo y lo que se puede cobrar."],
  ["opportunities", "/r/opportunities", "Trabajos que podrías ganar y sus ofertas."],
  ["offers", "/trabajo/ofertas", "Propuestas por versiones, con su costo y margen."],
  ["time-entries", "/r/time-entries", "Horas de cada persona en cada proyecto."],
  ["contract-changes", "/r/contract-changes", "Adiciones, suspensiones y otros cambios firmados."],
  ["ventures", "/r/ventures", "Consorcios y uniones temporales: solo nuestra parte."],
  ["lab-orders", "/trabajo/ordenes", "Muestras, ensayos, informes y su costo."],
  ["lab-quotes", "/trabajo/cotizaciones", "Precios de ensayos y paquetes por cliente."],
  ["campaigns", "/r/campaigns", "Salidas de campo y toma de muestras."],
  ["samples", "/r/samples", "Buscar una muestra por su código."],
];
export const WorkHome = () => <><PageHead title="Trabajo" lead="Lo que ofreces, lo que ejecutas y lo que puedes cobrar." /><Directory items={HOME} /></>;

// --- Projects --------------------------------------------------------------------------------------------------------------
interface Financials {
  until: string;
  contract: Record<string, string>;
  measures: { key: string; label: string; value: string; resource: string; filters: Record<string, string> }[];
  cost: { spent: string; committed: string; to_complete: string | null; final: string | null; budget: string; result: string; margin: string | null; expected_margin: string | null };
  open_accruals: number; expenses_waiting: number;
}

export function ProjectPage({ id }: { id: string }) {
  const fin = useData<Financials>(`projects/${id}/financials`);
  const { meta } = useApp();
  const [asking, setAsking] = useState("");
  return (
    <>
      <RecordPage resource="projects" id={id} lead={(p) => [p["party__label"], p["municipality"], p["contract_number"] && `Contrato ${p["contract_number"]}`].filter(Boolean).join(". ")}
        extra={(p) => meta.resources["claims"]?.can_create && ["active", "suspended"].includes(p["status"]) && <Button kind="primary" onClick={() => setAsking("claims")}>Preparar un acta de cobro</Button>}>
        {(p) => (
          <Loaded query={fin} what="las cifras">{(f) => (
            <>
              <Section title="Cómo va el proyecto" note={`Cada medida responde a algo distinto. Datos al ${day(f.until)}.`}>
                <div className="figures">{f.measures.map((m) => <Link key={m.key} to={`/informes/projects?detalle=${encodeURIComponent(`field=${m.key}&project=${id}&until=${f.until}`)}`} state={{ from: { to: `/trabajo/proyectos/${id}`, label: p.label } }}><span>{m.label}</span><strong className="num">{money(m.value)}</strong></Link>)}</div>
              </Section>
              <Section title="Contrato">
                <Facts items={[["Valor inicial", <Money value={f.contract["initial"]} />], ["Cambios firmados", <Money value={f.contract["approved_changes"]} />], ["Valor vigente", <Money value={f.contract["current"]} strong />], ["Cobrado en actas", <Money value={f.contract["claimed"]} />], ["Falta por cobrar en actas", <Money value={f.contract["remaining"]} strong />]]} />
                {!isZero(f.contract["unsigned"]) && <Notice tone="warn">Hay cambios por {money(f.contract["unsigned"])} sin firmar. No aumentan lo que puedes cobrar.</Notice>}
              </Section>
              <Section title="Costo y resultado">
                <Facts items={[["Presupuesto", <Money value={f.cost.budget} />], ["Gastado hasta hoy", <Money value={f.cost.spent} />], ["Comprometido en compras", <Money value={f.cost.committed} />], ["Falta por gastar", f.cost.to_complete ? <Money value={f.cost.to_complete} /> : "Nadie lo ha estimado"], ["Resultado hasta hoy", <Money value={f.cost.result} strong />], ["Margen hasta hoy", percent(f.cost.margin)], ["Margen esperado al terminar", f.cost.expected_margin ? percent(f.cost.expected_margin) : "Falta estimar lo que resta"]]} />
                {f.expenses_waiting > 0 && <Notice tone="warn" action={<LinkButton to={`/dinero/por-pagar?project=${id}`}>Ver gastos</LinkButton>}>{plural(f.expenses_waiting, "gasto espera", "gastos esperan")} aprobación. El costo real puede ser mayor.</Notice>}
              </Section>
            </>
          )}</Loaded>
        )}
      </RecordPage>
      {asking && <NewClaim project={id} onClose={() => setAsking("")} />}
    </>
  );
}
function NewClaim({ project, onClose }: { project: string; onClose: () => void }) {
  const { refresh } = useApp();
  const navigate = useNavigate();
  return <CreateDialog resource="claims" fixed={{ project }} onClose={onClose} onCreated={(r) => { void refresh(); void navigate(`/trabajo/actas/${r.id}`); }} />;
}

interface Billing { rows: { label: string; amount: string; sign: 1 | -1 }[]; expected_cash: string; check: Record<string, string>; fiscal_note: string }
export function ClaimPage({ id }: { id: string }) {
  const { api, can, refresh, meta } = useApp();
  const billing = useData<Billing>(`claims/${id}/billing-preview`);
  const [editing, setEditing] = useState(false);
  const submit = useSubmit();
  return (
    <RecordPage resource="claims" id={id} lead={(c) => `Del ${day(c["start"])} al ${day(c["end"])}.`} extra={(c) => c["detail"].invoice && <LinkButton kind="primary" to={`/dinero/por-cobrar/${c["detail"].invoice.id}`}>Ver la factura</LinkButton>}>
      {(c) => {
        const d = c["detail"];
        const draft = ["draft", "rejected"].includes(c["status"]) && can("project.write");
        const p = d.proposal as Record<string, string> | null;
        const differs = draft && p && ["advance_amount", "guarantee"].some((k) => p[k] !== undefined && p[k] !== c[k] && !isZero(p[k]));
        return (
          <>
            <Problem error={submit.error} />
            {!isZero(d.check.excess) && <Notice tone="error" title="Supera el valor del contrato">Esta acta pasa el valor vigente por {money(d.check.excess)}. {!isZero(d.check.unsigned_changes) && `Hay ${money(d.check.unsigned_changes)} en cambios sin firmar.`}</Notice>}
            <Loaded query={billing}>{(b) => (
              <Section title="Cuánto cobras y cuánto llega" note={b.fiscal_note}>
                <table className="sum"><tbody>
                  {b.rows.filter((r, i) => i === 0 || !isZero(r.amount)).map((r) => <tr key={r.label}><th scope="row">{r.label}</th><td><Money value={r.sign < 0 ? `-${r.amount}` : r.amount} /></td></tr>)}
                  <tr className="line"><th scope="row">Debe llegar al banco</th><td><Money value={b.expected_cash} strong /></td></tr>
                </tbody></table>
              </Section>
            )}</Loaded>
            {differs && (
              <Notice title="Descuentos según el contrato" action={<Button busy={submit.busy} onClick={() => void submit.run(["propuesta", c.version], () => api.edit("claims", c, Object.fromEntries(Object.entries(p!).filter(([k]) => meta.resources["claims"]!.fields.some((f) => f.key === k && f.editable))))).then((r) => r && announce("Descuentos aplicados al borrador."))}>Usar estos descuentos</Button>}>
                Anticipo que se descuenta: {money(p!["advance_amount"])}. Garantía que retiene el cliente: {money(p!["guarantee"])}.
              </Notice>
            )}
            <Section title="Cantidades de esta acta" action={draft ? <Button onClick={() => setEditing(true)}>{d.lines.length ? "Cambiar cantidades" : "Agregar cantidades"}</Button> : undefined}>
              {d.lines.length ? <Table caption="Cantidades" rows={d.lines as Row[]} id={(_, i) => String(i)} columns={[
                { key: "d", label: "Concepto", render: (l) => l["description"] }, { key: "p", label: "Antes", money: true, render: (l) => decimal(l["previous"]) }, { key: "q", label: "En esta acta", money: true, render: (l) => decimal(l["quantity"]) },
                { key: "r", label: "Tarifa", money: true, render: (l) => <Money value={l["rate"]} /> }, { key: "a", label: "Valor", money: true, render: (l) => <Money value={l["amount"]} /> },
              ]} /> : <p className="small">Esta acta se cobra por un valor global.</p>}
            </Section>
            <Section title="Frente al contrato"><Facts items={[["Valor vigente", <Money value={d.check.cap} />], ["Cobrado antes", <Money value={d.check.claimed_before} />], ["Esta acta", <Money value={d.check.this_claim} />], ["Quedaría por cobrar", <Money value={d.check.remaining} strong />]]} /></Section>
            {editing && <ClaimLines claim={c} onClose={() => setEditing(false)} onSave={async (v, key) => { await api.act("claims/{id}/lines", v, { on: c, key }); await refresh(); setEditing(false); }} />}
          </>
        );
      }}
    </RecordPage>
  );
}
function ClaimLines({ claim, onClose, onSave }: { claim: Row; onClose: () => void; onSave: (v: object, key: string) => Promise<void> }) {
  const f = (key: string, label: string, type: Field["type"], required = false, more: Partial<Field> = {}): Field => ({ key, label, type, required, editable: true, help: "", ...more });
  return (
    <Dialog title="Cantidades del acta" wide onClose={onClose}>
      <p>Usa un concepto del contrato, o escribe la descripción y la tarifa.</p>
      <RecordForm draftKey={`cantidades-${claim.id}`} submit="Guardar cantidades" onCancel={onClose} initial={{ lines: claim["detail"].lines }} onSubmit={onSave}
        fields={[f("lines", "Cantidades", "rows", true, { fields: [f("item", "Concepto del contrato", "ref", false, { resource: "contract-items" }), f("description", "Descripción", "text"), f("quantity", "Cantidad", "decimal", true), f("rate", "Tarifa", "money")] })]} />
    </Dialog>
  );
}

// --- Offers and quotes --------------------------------------------------------------------------------------------------------
export function OfferPage({ id }: { id: string }) {
  return (
    <RecordPage resource="offers" id={id} lead={(o) => o["status"] === "draft" ? "Borrador. Puedes cambiar sus costos." : "Esta versión ya no cambia. Copia una nueva para ajustar."}>
      {(o) => (
        <>
          {(o["totals"].warnings as string[]).map((w) => <Notice key={w} tone="warn">{w}</Notice>)}
          <Section title="Cómo se forma el precio">
            <table className="sum"><tbody>
              <tr><th scope="row">Costo del personal</th><td><Money value={o["totals"].staff_base} /></td></tr>
              <tr><th scope="row">Personal con factor de {decimal(o["factor"])}</th><td><Money value={o["totals"].staff_loaded} /></td></tr>
              <tr><th scope="row">Otros costos directos</th><td><Money value={o["totals"].direct} /></td></tr>
              {!isZero(o["totals"].profit) && <tr><th scope="row">Utilidad</th><td><Money value={o["totals"].profit} /></td></tr>}
              <tr className="line"><th scope="row">Precio antes de IVA</th><td><Money value={o["totals"].subtotal} strong /></td></tr>
              <tr><th scope="row">IVA</th><td><Money value={o["totals"].vat} /></td></tr>
              <tr className="line"><th scope="row">Total</th><td><Money value={o["totals"].total} strong /></td></tr>
            </tbody></table>
            <Facts items={[["Margen sobre la venta", percent(o["totals"].margin_on_sales)], ["Recargo sobre el costo", percent(o["totals"].markup_on_cost)]]} />
          </Section>
          <Section title="Costos de la oferta"><RecordList resource="offer-lines" fixed={{ offer: id }} embedded hideCreate={o["status"] !== "draft"} /></Section>
        </>
      )}
    </RecordPage>
  );
}
export function LabQuotePage({ id }: { id: string }) {
  return (
    <RecordPage resource="lab-quotes" id={id}>
      {(q) => (
        <>
          {(q["totals"].to_review as unknown[]).length > 0 && <Notice tone="warn">Calidad debe confirmar el alcance de {plural((q["totals"].to_review as unknown[]).length, "concepto", "conceptos")} antes de aprobarla.</Notice>}
          <Section title="Valor de la cotización"><Facts items={[["Antes de IVA", <Money value={q["totals"].subtotal} strong />], ["Válida hasta", day(q["valid_until"])]]} /></Section>
          <Section title="Conceptos" note="Los parámetros incluidos en un paquete no se cobran otra vez."><RecordList resource="lab-quote-lines" fixed={{ quote: id }} embedded hideCreate={q["status"] !== "draft"} /></Section>
        </>
      )}
    </RecordPage>
  );
}

// --- Laboratory order -----------------------------------------------------------------------------------------------------------
interface Costs { categories: Record<string, { label: string; amount: string; pending: boolean; items: { id: string; description: string; amount: string; date: string }[] }>; total: string; per_sample: string | null; revenue: string; result: string | null; margin: string | null; margin_note: string; per_sample_note: string }
interface Units { rows: { id: string; description: string; unit: string; authorized: string; eligible: string; included: boolean; billed: string; to_bill: string; price: string; amount: string; exclusion: string }[]; total: string }
interface Recon { rows: { id: string; concept: string; quoted: string; authorized: string; received: string; processed: string; reported: string; billed: string; gaps: string[] }[] }

export function LabOrderPage({ id }: { id: string }) {
  const { api, can } = useApp();
  const [occurrence, setOccurrence] = useState<Row | null>(null);
  const { meta } = useApp();
  const waiting = useData<Page>(meta.resources["occurrences"] ? `occurrences?order=${id}&decision=pending` : null);
  const decide = meta.resources["occurrences"]?.actions.find((a) => a.path === "occurrences/{id}/decide");
  return (
    <RecordPage resource="lab-orders" id={id} primary="lab-orders/{id}/samples" lead={(o) => o["kind"] === "internal" ? "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta." : [o["party__label"], o["municipality"], o["due_date"] && `Entrega ${day(o["due_date"])}`].filter(Boolean).join(". ")}
      extra={(o) => <>{o["project"] && <LinkButton to={`/trabajo/proyectos/${o["project"]}`}>Ver proyecto</LinkButton>}{can("lab.read") && <a className="btn plain" href={`${api.base}labels/${id}`} target="_blank" rel="noreferrer">Imprimir etiquetas</a>}</>}
      tabs={[{ key: "costos", label: "Costos", render: (o) => <OrderCosts id={id} order={o} /> }, { key: "cobro", label: "Qué se cobra", render: (o) => <OrderBilling id={id} order={o} /> }]}>
      {(o) => {
        const s = o["summary"].samples as Record<string, number>;
        return (
          <>
            {waiting.data?.results.map((w) => (
              <Notice key={w.id} tone="warn" title={w["description"]} action={decide && <Button kind="primary" onClick={() => setOccurrence(w)}>Revisar cobro</Button>}>
                {w["kind"] === "repeat" ? "Esta repetición cuesta dinero. Indica si la empresa asume el costo o si el cliente aprobó un cobro adicional." : "Falta decidir quién asume este costo."} Costo: {money(w["cost"])}.
              </Notice>
            ))}
            <Section title="Muestras">
              <div className="figures small-figures">{([["Por recibir", s["pending"]], ["Aceptadas", s["accepted"]], ["Rechazadas", s["rejected"]], ["No llegaron", s["missing"]]] as const).map(([l, n]) => <div key={l}><span>{l}</span><strong className="num">{n}</strong></div>)}</div>
              <RecordList resource="samples" fixed={{ order: id }} embedded hideCreate />
            </Section>
            <Reconcile id={id} />
            <Section title="Novedades" note="Repeticiones, controles y pedidos adicionales. Cada uno indica quién lo paga."><RecordList resource="occurrences" fixed={{ order: id }} embedded /></Section>
            {occurrence && decide && <ActionDialog action={decide} row={occurrence} onClose={() => setOccurrence(null)} />}
          </>
        );
      }}
    </RecordPage>
  );
}
function Reconcile({ id }: { id: string }) {
  const r = useData<Recon>(`lab/orders/${id}/reconcile`);
  if (!r.data?.rows.length) return null;
  return (
    <Section title="De lo cotizado a lo cobrado" note="Si una cifra no coincide con la anterior, mira la nota.">
      <Table caption="Seguimiento de conceptos" rows={r.data.rows} id={(x) => x.id} main="reported" columns={[
        { key: "c", label: "Concepto", render: (x) => x.concept }, ...([["quoted", "Cotizado"], ["authorized", "Autorizado"], ["received", "Recibido"], ["processed", "Procesado"], ["reported", "Informado"], ["billed", "Cobrado"]] as const).map(([k, l]) => ({ key: k, label: l, money: true, render: (x: Recon["rows"][number]) => decimal(x[k]) })),
        { key: "g", label: "Nota", render: (x) => x.gaps.length ? x.gaps.join(". ") : "Coincide" },
      ]} />
    </Section>
  );
}
function OrderCosts({ id, order }: { id: string; order: Row }) {
  const c = useData<Costs>(`lab/orders/${id}/costs`);
  const { can } = useApp();
  return (
    <Loaded query={c} what="los costos">{(d) => (
      <Section title="Cuánto costó esta orden" note={d.margin_note || d.per_sample_note}>
        <table className="sum"><tbody>
          {Object.values(d.categories).map((k) => <tr key={k.label}><th scope="row">{k.label}{k.pending && <span className="small"> Falta registrar</span>}{k.items.length > 0 && <details><summary>{plural(k.items.length, "registro", "registros")}</summary><ul className="plain-list">{k.items.map((i) => <li key={i.id}>{i.description} <span className="small">{day(i.date)}</span> <Money value={i.amount} /></li>)}</ul></details>}</th><td><Money value={k.amount} /></td></tr>)}
          <tr className="line"><th scope="row">Costo total</th><td><Money value={d.total} strong /></td></tr>
          {d.per_sample && <tr><th scope="row">Costo por muestra</th><td><Money value={d.per_sample} /></td></tr>}
          {order["kind"] !== "internal" && <><tr><th scope="row">Venta antes de IVA</th><td><Money value={d.revenue} /></td></tr><tr className="line"><th scope="row">Resultado</th><td>{d.result === null ? "Todavía no se puede calcular" : <><Money value={d.result} strong />{d.margin && ` (${percent(d.margin)})`}</>}</td></tr></>}
        </tbody></table>
        {can("lab.write") && <RecordList resource="order-costs" fixed={{ order: id }} embedded />}
        <Entries resource="lab-orders" id={id} />
      </Section>
    )}</Loaded>
  );
}
function OrderBilling({ id, order }: { id: string; order: Row }) {
  const u = useData<Units>(order["kind"] === "internal" ? null : `lab/orders/${id}/billable-units`);
  if (order["kind"] === "internal") return <Notice title="No se factura" action={order["project"] && <LinkButton to={`/trabajo/proyectos/${order["project"]}`}>Ver proyecto</LinkButton>}>Este trabajo se incluirá en el costo del proyecto. No se creará otra venta.</Notice>;
  return (
    <Section title="Qué se puede cobrar" action={<Actions row={order} resource="lab-orders" primary="lab/orders/{id}/invoice" hide={(["lab-orders/{id}/load-quote", "lab-orders/{id}/samples", "lab-orders/{id}/receive-all"])} />}>
      <Loaded query={u}>{(d) => <Table caption="Conceptos por cobrar" rows={d.rows} id={(r) => r.id} columns={[
        { key: "d", label: "Concepto", render: (r) => <>{r.description}{r.exclusion && <><br /><span className="small">{r.exclusion}</span></>}</> },
        { key: "a", label: "Autorizado", money: true, render: (r) => decimal(r.authorized) }, { key: "b", label: "Ya cobrado", money: true, render: (r) => decimal(r.billed) }, { key: "t", label: "Por cobrar", money: true, render: (r) => decimal(r.to_bill) },
        { key: "p", label: "Precio", money: true, render: (r) => <Money value={r.price} /> }, { key: "v", label: "Valor", money: true, render: (r) => <Money value={r.amount} /> },
      ]} foot={["Total por cobrar", "", "", "", "", <Money key="t" value={d.total} strong />]} />}</Loaded>
    </Section>
  );
}
