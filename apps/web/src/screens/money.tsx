import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { send } from "../api";
import { applies, useApp, useData, useSubmit } from "../app";
import { day, isZero, money, moment, plural } from "../format";
import type { Field, Page, Row } from "../types";
import { Button, Dialog, Empty, Facts, LinkButton, Loaded, Money, Notice, PageHead, Problem, Section, Table, announce, useNarrow } from "../ui/base";
import { RecordForm, RefPicker } from "../ui/form";
import { ActionDialog, RecordList, RecordPage } from "../ui/records";
import { Original, type Evidence } from "./document";

const HOME: [string, string, string][] = [
  ["invoices", "/dinero/por-cobrar", "Lo que te deben los clientes y cuándo pagarán."],
  ["bills", "/dinero/por-pagar", "Facturas de proveedores, su revisión y lo que falta pagar."],
  ["bank-lines", "/dinero/bancos", "Extractos, saldos y dinero por explicar."],
  ["payments", "/dinero/pagos", "Pagos preparados, aprobados y confirmados."],
  ["expenses", "/r/expenses", "Caja menor, viáticos y tarjeta."],
  ["party-accounts", "/r/party-accounts", "Cuentas de quienes reciben tus pagos, verificadas antes de pagar."],
  ["advances", "/r/advances", "Dinero recibido o entregado antes del trabajo."],
  ["purchase-orders", "/r/purchase-orders", "Compras autorizadas antes de recibir la factura."],
  ["notes", "/r/notes", "Notas que corrigen una factura."],
  ["loans", "/r/loans", "Créditos, arriendos y sus cuotas."],
];
const TITLES: Record<string, string> = { invoices: "Por cobrar", bills: "Por pagar", "bank-lines": "Bancos" };

export function Directory({ items }: { items: [string, string, string][] }) {
  const { meta } = useApp();
  return <ul className="directory">{items.filter(([r]) => meta.resources[r]).map(([r, to, text]) => <li key={r}><Link to={to}>{TITLES[r] ?? meta.resources[r]!.label}</Link><p className="small">{text}</p></li>)}</ul>;
}
export const MoneyHome = () => <><PageHead title="Dinero" lead="Lo que entra, lo que sale y lo que falta aclarar." /><Directory items={HOME} /></>;

// --- Expenses ---------------------------------------------------------------------------------------------------------------
export function PayablePage() {
  const { can } = useApp();
  const [params, setParams] = useSearchParams();
  return (
    <>
      <PageHead title="Por pagar" lead="Cada gasto muestra su soporte, quién lo aprobó y lo que falta pagar.">
        {can("document.import") && <LinkButton kind="primary" to="/pendientes?subir=1">Subir una factura</LinkButton>}
        {can("payment.prepare") && <Button onClick={() => setParams({ preparar: "1" })}>Preparar un pago</Button>}
      </PageHead>
      {params.get("preparar") === "1" && <PreparePayment onClose={() => setParams({}, { replace: true })} />}
      <RecordList resource="bills" />
    </>
  );
}

export function BillPage({ id }: { id: string }) {
  const { can, meta } = useApp();
  const narrow = useNarrow();
  const [paying, setPaying] = useState(false);
  const [viewing, setViewing] = useState(false);
  const bill = useData<Row>(`bills/${id}`);
  const doc = bill.data?.["document"] as string | undefined;
  const ev = useData<Evidence>(doc && meta.resources["documents"] ? `documents/${doc}/evidence` : null);
  return (
    <>
      <RecordPage resource="bills" id={id} primary={(b) => (b["status"] === "posted" && !isZero(b["balance"]) && can("payment.prepare") ? "" : "bills/{id}/submit")} lead={(b) => LEAD[b["status"]]} extra={(b) => <>
        {b["status"] === "posted" && !isZero(b["balance"]) && can("payment.prepare") && <Button kind="primary" onClick={() => setPaying(true)}>Preparar el pago</Button>}
        {narrow && ev.data && <Button onClick={() => setViewing(true)}>Ver original</Button>}
      </>}>
        {(b) => (
          <>
            {b["status"] === "returned" && b["review_note"] && <Notice tone="warn" title="Lo devolvieron para corregir">{b["review_note"]}</Notice>}
            {["draft", "returned"].includes(b["status"]) && <Ready bill={b} />}
            <div className={ev.data && !narrow ? "side-by-side" : ""}>
              {ev.data && !narrow && <Section title="Documento original"><Original files={ev.data.files} fields={ev.data.fields} /></Section>}
              <Section title="Valores"><Facts items={[
                ["Antes de impuestos", <Money value={b["subtotal"]} />], ["IVA", <Money value={b["vat"]} />], ...(isZero(b["withholding"]) ? [] : [["Retención practicada", <Money value={b["withholding"]} />] as [string, React.ReactNode]]),
                ["Total", <Money value={b["total"]} strong />], ...(["draft", "review"].includes(b["status"]) ? [] : [["Falta pagar", <Money value={b["balance"]} strong />] as [string, React.ReactNode]]),
              ]} />
                {doc && <p><Link to={`/documentos/${doc}`}>Ver el documento y de dónde salió cada dato</Link></p>}
              </Section>
            </div>
            <Entries resource="bills" id={id} />
          </>
        )}
      </RecordPage>
      {paying && bill.data && <PreparePayment first={bill.data} onClose={() => setPaying(false)} />}
      {viewing && ev.data && <Dialog title="Documento original" wide onClose={() => setViewing(false)}><Original files={ev.data.files} fields={ev.data.fields} /></Dialog>}
    </>
  );
}
const LEAD: Record<string, string> = {
  draft: "Está en borrador. Complétalo y envíalo a contabilidad.", review: "Contabilidad lo está revisando.", posted: "Aprobado. Ya hace parte de lo que debes.",
  returned: "Necesita una corrección antes de aprobarse.", reversed: "Se corrigió con un reverso. El registro original se conserva.",
};

function Ready({ bill }: { bill: Row }) {
  const missing = [
    !bill["project"] && !bill["order"] && !bill["cost_center"] && "Elige a qué proyecto, orden o área corresponde.",
    !bill["support"]?.conformity && "Adjunta la prueba de que recibiste el bien o servicio.",
  ].filter(Boolean) as string[];
  if (!missing.length) return <Notice tone="good">Está completo. Puedes enviarlo a revisión.</Notice>;
  return (
    <Notice tone="warn" title="Antes de enviarlo a revisión"><ul>{missing.map((m) => <li key={m}>{m}</li>)}</ul>
      {!bill["support"]?.conformity && <Conformity bill={bill} />}
    </Notice>
  );
}
function Conformity({ bill }: { bill: Row }) {
  const { api } = useApp();
  const submit = useSubmit();
  return (
    <>
      <Problem error={submit.error} />
      <label className="btn plain file-btn">{submit.busy ? "Subiendo…" : "Adjuntar conformidad"}<input type="file" className="sr-only" onChange={(e) => {
        const f = e.target.files?.[0]; if (!f) return;
        const form = new FormData(); form.set("file", f); form.set("purpose", "conformity");
        void submit.run(f.name, () => api.upload(`attachments/bills/${bill.id}`, form)).then((r) => r && announce("Conformidad adjunta."));
        e.target.value = "";
      }} /></label>
    </>
  );
}

export function Entries({ resource, id }: { resource: string; id: string }) {
  const { can, advanced } = useApp();
  const entries = useData<{ results: Row[] }>(can("ledger.read") ? `entries/for/${resource}/${id}` : null);
  if (!entries.data?.results.length) return null;
  return (
    <Section title="En los libros" note={advanced ? undefined : "Así quedó registrado en la contabilidad. Débitos y créditos siempre suman lo mismo."}>
      {entries.data.results.map((e) => <div key={e.id} className="deep"><h3><Link to={`/r/entries/${e.id}`}>{e["number"]}</Link> <span className="small">{day(e["date"])}. {e["memo"]}</span></h3><Lines lines={e["lines"]} /></div>)}
    </Section>
  );
}
export const Lines = ({ lines }: { lines: { account: string; debit: string; credit: string; project: string; memo: string }[] }) => (
  <Table caption="Líneas del asiento" rows={lines} id={(_, i) => String(i)} main="debit" columns={[
    { key: "a", label: "Cuenta", render: (l) => <>{l.account}{l.project && <span className="small"> {l.project}</span>}</> },
    { key: "debit", label: "Débito", money: true, render: (l) => isZero(l.debit) ? "" : <Money value={l.debit} /> },
    { key: "credit", label: "Crédito", money: true, render: (l) => isZero(l.credit) ? "" : <Money value={l.credit} /> },
  ]} />
);

// --- Payments ----------------------------------------------------------------------------------------------------------------
function PreparePayment({ first, onClose }: { first?: Row; onClose: () => void }) {
  const { api, refresh } = useApp();
  const navigate = useNavigate();
  const bills = useData<Page>(`bills?status=posted&page_size=100${first ? `&supplier=${first["supplier"]}` : ""}`);
  const [chosen, setChosen] = useState<Record<string, boolean>>(first ? { [first.id]: true } : {});
  const [bank, setBank] = useState("");
  const [account, setAccount] = useState("");
  const [concept, setConcept] = useState("");
  const submit = useSubmit();
  const open = (bills.data?.results ?? []).filter((b) => !isZero(b["balance"]));
  const picked = open.filter((b) => chosen[b.id]);
  const supplier = picked[0]?.["supplier"] as string | undefined;
  const mixed = picked.some((b) => b["supplier"] !== supplier);
  const rows = picked.map((b) => ({ bill: b.id, amount: b["balance"] as string }));
  const total = String(picked.reduce((n, b) => n + BigInt(String(b["balance"]).replace(".", "")), 0n)).replace(/(\d\d)$/, ".$1");
  async function go() {
    if (mixed) {
      const out = await submit.run([rows, bank], (key) => api.run<"payments/prepare-batch", { results?: Row[] }>("payments/prepare-batch", { bills: rows, bank_account: bank }, { key }));
      if (out) { announce("Pagos preparados. Falta la aprobación de otra persona."); void navigate("/dinero/pagos"); }
    } else {
      const out = await submit.run([rows, bank, account, concept], (key) => api.run("payments/prepare", { bills: rows, bank_account: bank, beneficiary: account, concept: concept || `Pago ${picked.map((b) => b["number"]).join(", ")}` }, { key }));
      if (out) { await refresh(); announce("Pago preparado. Falta la aprobación de otra persona."); void navigate(`/dinero/pagos/${out.id}`); }
    }
  }
  return (
    <Dialog title="Preparar un pago" onClose={onClose} wide>
      <p>Prepararlo no mueve dinero. Después otra persona debe aprobarlo.</p>
      <Problem error={submit.error} />
      <Loaded query={bills}>{() => open.length ? (
        <>
          <fieldset className="field"><legend>¿Qué vas a pagar?</legend><div className="options column">{open.map((b) => <label key={b.id} className="option"><input type="checkbox" checked={Boolean(chosen[b.id])} onChange={(e) => setChosen({ ...chosen, [b.id]: e.target.checked })} /><span>{b.label}, vence {day(b["due_date"])}</span><Money value={b["balance"]} /></label>)}</div></fieldset>
          <div className="field"><label htmlFor="pago-banco">Desde cuál cuenta tuya</label><RefPicker resource="bank-accounts" value={bank} onChange={setBank} aria={{ id: "pago-banco" }} /></div>
          {supplier && !mixed && <div className="field" key={supplier}><label htmlFor="pago-cuenta">Cuenta de quien recibe</label><p className="small">Solo sirven las cuentas verificadas por un canal conocido.</p><RefPicker resource="party-accounts" filters={`&party=${supplier}`} value={account} onChange={setAccount} aria={{ id: "pago-cuenta" }} /></div>}
          {mixed && <Notice>Elegiste varios proveedores. Se prepara un pago para cada uno, a su cuenta verificada.</Notice>}
          {!mixed && <div className="field"><label htmlFor="pago-concepto">Concepto <span className="optional">(opcional)</span></label><input id="pago-concepto" value={concept} onChange={(e) => setConcept(e.target.value)} /></div>}
          <p>Total a pagar: <strong className="num">{picked.length ? money(total) : "—"}</strong></p>
          <div className="form-foot"><Button kind="primary" busy={submit.busy} disabled={!picked.length || !bank || (!mixed && !account)} onClick={() => void go()}>Preparar el pago</Button><Button kind="quiet" onClick={onClose}>Cancelar</Button></div>
        </>
      ) : <Empty title="No hay gastos aprobados por pagar." />}</Loaded>
    </Dialog>
  );
}

export function PaymentPage({ id }: { id: string }) {
  const { can, meta, refresh } = useApp();
  const submit = useSubmit();
  const [sending, setSending] = useState(false);
  const practice = meta.org.mode === "practice";
  return (
    <RecordPage resource="payments" id={id} primary="payment-intents/{id}/approve" lead={(p) => PAY[p["status"]]} extra={(p) => <>
      {practice && p["status"] === "approved" && can("payment.execute") && <Button kind="primary" onClick={() => setSending(true)}>Enviar al banco de práctica</Button>}
      {["sent", "unknown"].includes(p["status"]) && p["detail"].attempts.length > 0 && <Button kind="primary" busy={submit.busy} onClick={() => void submit.run("estado", () => send("POST", `organizations/${meta.org.id}/payments/${id}/external-status`, {})).then(() => refresh())}>Consultar estado</Button>}
    </>}>
      {(p) => (
        <>
          <Problem error={submit.error} />
          {p["status"] === "unknown" && <Notice tone="warn" title="Sin respuesta todavía">Enviamos la solicitud y aún no tenemos respuesta. Verificaremos su estado antes de intentar de nuevo.</Notice>}
          {(p["detail"].alerts as string[]).map((a) => <Notice key={a} tone="warn">{a}</Notice>)}
          <Section title="Qué se paga">
            <Facts items={[["A quién", p["party__label"]], ["Cuenta de quien recibe", p["beneficiary__label"]], ["Sale de", p["bank_account__label"]], ["Valor", <Money value={p["amount"]} strong />]]} />
            <Table caption="Gastos incluidos" rows={p["detail"].lines as Row[]} id={(l) => l["bill"]} columns={[
              { key: "l", label: "Gasto", render: (l) => <Link to={`/dinero/gastos/${l["bill"]}`}>{l.label}</Link> },
              { key: "a", label: "Se paga", money: true, render: (l) => <Money value={l["amount"]} /> },
              { key: "b", label: "Quedaría debiendo", money: true, render: (l) => <Money value={l["balance_after"]} /> },
            ]} />
          </Section>
          <Section title="Aprobaciones" note={`Necesita ${plural(p["detail"].needed, "aprobación", "aprobaciones")}. Quien prepara el pago no puede aprobarlo.`}>
            {p["detail"].approvals.length ? <ul className="plain-list">{(p["detail"].approvals as { user: string; at: string; valid: boolean }[]).map((a, i) => <li key={i}>{a.user} <span className="small">{moment(a.at)}{!a.valid && ". Se anuló porque el pago cambió"}</span></li>)}</ul> : <p className="small">Todavía nadie lo aprueba.</p>}
          </Section>
          {p["detail"].attempts.length > 0 && <Section title="Envíos"><ul className="plain-list">{(p["detail"].attempts as { id: string; label: string; key: string }[]).map((a) => <li key={a.id}>{a.label} <span className="small">Referencia {a.key}</span></li>)}</ul></Section>}
          <Entries resource="payments" id={id} />
          {sending && (
            <Dialog title="Enviar al banco de práctica" onClose={() => setSending(false)}>
              <p>Es un banco simulado. Elige qué respuesta quieres probar.</p>
              <RecordForm submit="Enviar" onCancel={() => setSending(false)} initial={{ scenario: "ok" }} fields={[{ key: "scenario", label: "Respuesta del banco", type: "choice", required: true, editable: true, help: "", choices: [{ value: "ok", label: "Lo recibe" }, { value: "timeout", label: "No responde" }, { value: "reject", label: "Lo rechaza" }] }]}
                onSubmit={async (v) => { await send("POST", `organizations/${meta.org.id}/payment-intents/${id}/execute`, v, { "If-Match": `"${p.version}"`, "Idempotency-Key": crypto.randomUUID() }); await refresh(); setSending(false); }} />
            </Dialog>
          )}
          {!practice && p["status"] === "approved" && <Notice title="Ahora haz el pago en el portal de tu banco">Cuando termines, usa «Registrar que se envió por el banco». Cauce no mueve dinero.</Notice>}
        </>
      )}
    </RecordPage>
  );
}
const PAY: Record<string, string> = {
  prepared: "Espera la aprobación de otra persona.", approved: "Aprobado. Todavía no ha salido dinero.", sent: "Enviado. Falta el comprobante del banco.", unknown: "El banco no respondió. No lo repitas.",
  confirmed: "El banco lo confirmó. Falta verlo en el extracto.", reconciled: "Pagado y visto en el extracto.", returned: "El banco lo devolvió. La deuda sigue abierta.", cancelled: "Se canceló antes de enviarse.",
};

// --- Sales invoices ------------------------------------------------------------------------------------------------------------
const LINE_FIELDS: Field[] = [{
  key: "lines", label: "Conceptos", type: "rows", required: true, editable: true, help: "", fields: [
    { key: "description", label: "Qué cobras", type: "text", required: true, editable: true, help: "" },
    { key: "quantity", label: "Cantidad", type: "decimal", required: true, editable: true, help: "", default: "1" },
    { key: "unit_price", label: "Valor unitario", type: "money", required: true, editable: true, help: "" },
    { key: "vat_rate", label: "Tarifa de IVA", type: "decimal", required: false, editable: true, help: "Escribe 0,19 para el 19 %." },
  ],
}];

export function InvoicePage({ id }: { id: string }) {
  const { api, can, refresh, meta } = useApp();
  const [editing, setEditing] = useState(false);
  const [reminder, setReminder] = useState(false);
  const [release, setRelease] = useState<Row | null>(null);
  const [addDeduction, setAdd] = useState(false);
  const info = meta.resources["invoices"];
  return (
    <RecordPage resource="invoices" id={id} primary={(i) => (i["posted"] && !isZero(i["detail"].balance) && can("bank.match") ? "" : "invoices/{id}/post")} lead={(i) => leadOf(i)} extra={(i) => i["posted"] && !isZero(i["detail"].balance) && <>
      {can("bank.match") && <LinkButton to={`/dinero/bancos?factura=${id}`} kind="primary">Aplicar un abono</LinkButton>}
      <Button onClick={() => setReminder(true)}>Preparar recordatorio</Button></>}>
      {(i) => {
        const d = i["detail"];
        const draft = ["draft", "ready"].includes(i["prep_status"]);
        return (
          <>
            {d.collection === "partial" && <Notice tone="warn" title="Pago incompleto">Todavía falta que lleguen {money(d.expected_cash)} al banco.</Notice>}
            {!i["municipality"] && draft && <Notice tone="warn">Falta confirmar en qué municipio se prestó el servicio. Guardamos tu borrador.</Notice>}
            <Section title="Cuánto cobras y cuánto llega" note="Los descuentos bajan lo que llega al banco. No cambian lo que vendiste.">
              <table className="sum"><tbody>
                <tr><th scope="row">Valor antes de IVA</th><td><Money value={i["subtotal"]} /></td></tr>
                <tr><th scope="row">IVA</th><td><Money value={i["vat"]} /></td></tr>
                <tr className="line"><th scope="row">Total de la factura</th><td><Money value={i["total"]} strong /></td></tr>
                {(d.deductions as Row[]).map((x) => <tr key={x.id}><th scope="row">{x.label}{x["applied"] ? " (ya descontado)" : ""}<br /><span className="small">{x["support"]}</span>
                  {x["kind"] === "contract_guarantee" && x["applied"] && can("bank.match") && x["released"] !== x["amount"] && <><br /><button type="button" className="link" onClick={() => setRelease(x)}>Registrar devolución</button></>}</th><td><Money value={`-${x["amount"]}`} /></td></tr>)}
                <tr className="line"><th scope="row">Falta que llegue al banco</th><td><Money value={d.expected_cash} strong /></td></tr>
                {i["posted"] && <tr><th scope="row">Saldo de la factura</th><td><Money value={d.balance} /></td></tr>}
              </tbody></table>
              {can("invoice.write") && !isZero(i["total"]) && <Button onClick={() => setAdd(true)}>Agregar un descuento con soporte</Button>}
            </Section>
            <Section title="Conceptos" action={draft && can("invoice.write") ? <Button onClick={() => setEditing(true)}>{d.lines.length ? "Cambiar conceptos" : "Agregar conceptos"}</Button> : undefined}>
              {d.lines.length ? <Table caption="Conceptos" rows={d.lines as Row[]} id={(_, n) => String(n)} columns={[
                { key: "d", label: "Concepto", render: (l) => l["description"] }, { key: "q", label: "Cantidad", money: true, render: (l) => l["quantity"] },
                { key: "u", label: "Valor unitario", money: true, render: (l) => <Money value={l["unit_price"]} /> }, { key: "a", label: "Valor", money: true, render: (l) => <Money value={l["amount"]} /> },
              ]} /> : <p className="small">Todavía no tiene conceptos.</p>}
            </Section>
            {d.events.length > 0 && <Section title="Gestión de cobro"><ul className="plain-list">{(d.events as { kind: string; date: string; reference: string; note: string }[]).map((e, n) => <li key={n}><strong>{e.kind}</strong> {day(e.date)} {e.reference} <span className="small">{e.note}</span></li>)}</ul></Section>}
            <Entries resource="invoices" id={id} />
            {editing && <Dialog title="Conceptos de la factura" wide onClose={() => setEditing(false)}><RecordForm fields={LINE_FIELDS} initial={{ lines: d.lines }} submit="Guardar conceptos" draftKey={`conceptos-${id}`} onCancel={() => setEditing(false)}
              onSubmit={async (v, key) => { await api.act("invoices/{id}/lines", v, { on: i, key }); await refresh(); setEditing(false); }} /></Dialog>}
            {reminder && <Reminder id={id} onClose={() => setReminder(false)} />}
            {addDeduction && meta.resources["deductions"] && <NewDeduction invoice={i} onClose={() => setAdd(false)} />}
            {release && info && <Release deduction={release} onClose={() => setRelease(null)} />}
          </>
        );
      }}
    </RecordPage>
  );
}
function leadOf(i: Row) {
  if (i["prep_status"] === "void") return "Se descartó. No cuenta en tus cifras.";
  if (!i["posted"]) return i["prep_status"] === "ready" ? "Lista. Emítela en tu herramienta autorizada y registra su número aquí." : "Borrador. Todavía no es una venta.";
  return isZero(i["detail"].balance) ? "Pagada por completo." : `Vence el ${day(i["due_date"])}.`;
}
function NewDeduction({ invoice, onClose }: { invoice: Row; onClose: () => void }) {
  const { api, meta, refresh } = useApp();
  const fields = meta.resources["deductions"]!.fields.filter((f) => f.editable && f.key !== "invoice");
  return <Dialog title="Descuento con soporte" onClose={onClose}><p>Anota lo que el cliente descuenta y el documento que lo demuestra.</p><RecordForm fields={fields} submit="Guardar" onCancel={onClose} onSubmit={async (v, key) => { await api.create("deductions", { ...v, invoice: invoice.id }, key); await refresh(); onClose(); }} /></Dialog>;
}
function Release({ deduction, onClose }: { deduction: Row; onClose: () => void }) {
  const { meta } = useApp();
  const row = useData<Row>(`deductions/${deduction.id}`);
  const action = meta.resources["deductions"]?.actions.find((a) => a.path === "deductions/{id}/release");
  return row.data && action && applies(action.when, row.data) ? <ActionDialog action={action} row={row.data} onClose={onClose} /> : null;
}
function Reminder({ id, onClose }: { id: string; onClose: () => void }) {
  const r = useData<{ to: string; text: string; do_not_send: string[] }>(`invoices/${id}/reminder`);
  const [copied, setCopied] = useState(false);
  const text = r.data?.text ?? "";
  return (
    <Dialog title="Recordatorio para el cliente" onClose={onClose}>
      <p>Es un borrador. Cauce no lo envía: cópialo en tu correo si estás de acuerdo.</p>
      <Loaded query={r}>{(d) => <>{d.do_not_send.map((b) => <Notice key={b} tone="warn" title="Mejor no enviarlo todavía">{b}</Notice>)}<p>Para: {d.to}</p><textarea readOnly rows={9} aria-label="Texto del recordatorio" value={text} /><div className="form-foot"><Button kind="primary" onClick={() => void navigator.clipboard.writeText(text).then(() => setCopied(true))}>{copied ? "Copiado" : "Copiar texto"}</Button></div></>}</Loaded>
    </Dialog>
  );
}
