import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useApp, useData, useSubmit } from "../app";
import { day, isZero, money, plural } from "../format";
import type { Row } from "../types";
import { Button, Empty, Facts, LinkButton, Loaded, Money, Notice, PageHead, Problem, Section, Status, Table, announce } from "../ui/base";
import { RecordForm, RefPicker } from "../ui/form";
import { Actions, History, RecordList } from "../ui/records";
import { Entries } from "./money";

interface Rec { bank_account: string; label: string; books: string; statement: string | null; statement_date: string | null; difference: string | null; payments_not_in_bank: string; open_lines: number }

export function Banks() {
  const { can, meta } = useApp();
  const [params, setParams] = useSearchParams();
  const rec = useData<{ results: Rec[] }>("bank/reconciliation");
  const [batch, setBatch] = useState<string | null>(null);
  const invoice = params.get("factura");
  const uploading = params.get("subir") === "1" || batch !== null;
  return (
    <>
      <PageHead title="Bancos" lead="Compara lo que dice el banco con lo que está en tus libros.">
        {can("bank.import") && !uploading && <Button kind={invoice ? "plain" : "primary"} onClick={() => setParams({ ...(invoice && { factura: invoice }), subir: "1" })} data-help="subir-extracto">Subir extracto</Button>}
      </PageHead>
      {invoice && <Notice title="Elige el movimiento con el que pagaron la factura">Abre el movimiento y revisa el cruce. Si no está, sube el extracto.</Notice>}
      {uploading && <Statement batch={batch} setBatch={setBatch} close={() => { setBatch(null); setParams(invoice ? { factura: invoice } : {}, { replace: true }); }} />}
      <Section title="Saldos por cuenta">
        <Loaded query={rec} what="los saldos">{(d) => d.results.length ? <Table caption="Saldos por cuenta" rows={d.results} id={(r) => r.bank_account} main="books" columns={[
          { key: "l", label: "Cuenta", render: (r) => <Link to={`/r/bank-accounts/${r.bank_account}`}>{r.label}</Link> },
          { key: "books", label: "En tus libros", money: true, render: (r) => <Money value={r.books} /> },
          { key: "s", label: "Según el banco", money: true, render: (r) => r.statement ? <><Money value={r.statement} /><br /><span className="small">{day(r.statement_date)}</span></> : <span className="none">Sin extracto</span> },
          { key: "d", label: "Diferencia", money: true, render: (r) => r.difference === null ? "—" : isZero(r.difference) ? "Coincide" : <Money value={r.difference} /> },
          { key: "o", label: "Por explicar", render: (r) => r.open_lines ? plural(r.open_lines, "movimiento", "movimientos") : "Nada" },
        ]} /> : <Empty title="Todavía no hay cuentas de banco.">{meta.resources["bank-accounts"]?.can_create && <LinkButton kind="primary" to="/r/bank-accounts">Agregar una cuenta</LinkButton>}</Empty>}</Loaded>
      </Section>
      <Section title="Movimientos del extracto"><RecordList resource="bank-lines" /></Section>
    </>
  );
}

interface PreviewRow { number: number; state: string; message: string; data: Record<string, string>; raw: unknown }
const ROW: Record<string, string> = { valid: "Lista", duplicate: "Parece repetida", error: "Con error", imported: "Importada" };

function Statement({ batch, setBatch, close }: { batch: string | null; setBatch: (id: string) => void; close: () => void }) {
  const { api, meta } = useApp();
  const [account, setAccount] = useState("");
  const submit = useSubmit();
  const samples = useData<{ results: { key: string; name: string; explain: string }[] }>(meta.org.mode === "practice" ? "practice/files" : null);
  const preview = useData<{ batch: Row; rows: PreviewRow[] }>(batch ? `imports/${batch}/preview` : null);
  async function add(file: File) {
    const form = new FormData();
    form.set("file", file); form.set("kind", "bank"); form.set("bank_account", account);
    const r = await submit.run([file.name, file.size, account], () => api.upload<Row & { message?: string }>("imports/upload", form));
    if (r?.["status"] === "committed") announce(r["message"] ?? "Este archivo ya se importó.");
    else if (r) setBatch(r.id);
  }
  const [include, setInclude] = useState<number[]>([]);
  const ready = preview.data?.rows.filter((r) => r.state === "valid" || include.includes(r.number)) ?? [];
  return (
    <Section title="Subir extracto" note="Antes de guardar verás cada fila. Subir el mismo archivo dos veces no repite movimientos." action={<Button kind="quiet" onClick={close}>Cerrar</Button>}>
      <Problem error={submit.error} />
      {!batch && (
        <div className="fields">
          <div className="field"><label htmlFor="extracto-cuenta">¿De cuál cuenta es?</label><RefPicker resource="bank-accounts" value={account} onChange={setAccount} aria={{ id: "extracto-cuenta" }} /></div>
          <div className="actions">
            <label className={`btn primary file-btn${account ? "" : " disabled"}`}>{submit.busy ? "Leyendo…" : "Elegir archivo CSV o Excel"}<input type="file" className="sr-only" accept=".csv,.xlsx,.txt" disabled={!account || submit.busy} onChange={(e) => { const f = e.target.files?.[0]; if (f) void add(f); e.target.value = ""; }} /></label>
            {samples.data?.results.filter((s) => /extracto|statement/i.test(s.key + s.name)).map((s) => <Button key={s.key} disabled={!account} onClick={() => void fetch(`${api.base}practice/files/${s.key}`).then((r) => r.blob()).then((b) => add(new File([b], s.name)))}>{s.explain}</Button>)}
          </div>
          {!account && <p className="small">Primero elige la cuenta.</p>}
        </div>
      )}
      {batch && <Loaded query={preview} what="las filas">{(p) => (
        <>
          {p.batch["status"] === "needs_format" && (
            <Notice tone="warn" title="Ayúdanos a leer este archivo">{p.batch["message"] || "Hay fechas o números que se pueden leer de dos formas."}
              <RecordForm submit="Revisar de nuevo" initial={p.batch["options"]} fields={[
                { key: "date_format", label: "Cómo están escritas las fechas", type: "choice", required: true, editable: true, help: "", choices: [{ value: "dmy", label: "Día/mes/año" }, { value: "mdy", label: "Mes/día/año" }] },
                { key: "number_format", label: "Cómo están escritos los números", type: "choice", required: true, editable: true, help: "", choices: [{ value: "comma", label: "1.234,56" }, { value: "dot", label: "1,234.56" }] },
              ]} onSubmit={async (v, key) => { await api.act("imports/{id}/options", v, { on: p.batch, key }); await preview.refetch(); }} />
            </Notice>
          )}
          <Table caption="Filas del extracto" rows={p.rows} id={(r) => String(r.number)} columns={[
            { key: "n", label: "Fila", render: (r) => r.number },
            { key: "d", label: "Fecha", render: (r) => day(r.data["date"]) },
            { key: "t", label: "Descripción", render: (r) => r.data["description"] ?? "" },
            { key: "s", label: "Estado", render: (r) => <><Status value={r.state === "error" ? "failed" : r.state === "duplicate" ? "pending" : "ok"} label={ROW[r.state] ?? r.state} />{r.message && <span className="small"> {r.message}</span>}</> },
            { key: "a", label: "Valor", money: true, render: (r) => <Money value={r.data["amount"]} /> },
          ]} action={p.rows.some((r) => r.state === "duplicate" && !r.data["bank_id"]) ? (r) => r.state === "duplicate" && !r.data["bank_id"] && <label className="option"><input type="checkbox" checked={include.includes(r.number)} onChange={(e) => setInclude(e.target.checked ? [...include, r.number] : include.filter((n) => n !== r.number))} />Es otro movimiento, importarlo</label> : undefined} />
          {p.batch["status"] === "preview" && <div className="form-foot"><Button kind="primary" busy={submit.busy} disabled={!ready.length} onClick={() => void submit.run([batch, include], (key) => api.act("imports/{id}/commit", { include }, { on: p.batch, key })).then((r) => { if (r) { announce(`${plural(ready.length, "movimiento importado", "movimientos importados")}.`); close(); } })}>Importar {plural(ready.length, "movimiento", "movimientos")}</Button></div>}
        </>
      )}</Loaded>}
    </Section>
  );
}

interface Option { kind: string; id: string; version: number; label: string; date: string | null; expected: string; balance: string; reasons: string[] }
interface Candidates { line: Row; options: Option[]; suggested: string | null; note: string; classes: { value: string; label: string }[] }
interface Preview { invoice_total: string; expected_cash: string; cash: string; difference: string; by_kind: Record<string, string>; balance_after: string; message: string; errors: Record<string, string>; allocations: { kind: string; amount: string; source_id: string }[]; invoice: { id: string; version: number; label: string } }
const KINDS: Record<string, string> = { cash: "Dinero que entró", advance: "Anticipo que ya habías recibido", income_withholding: "Retención en la fuente", vat_withholding: "Retención de IVA", municipal_withholding: "Retención de ICA", contract_guarantee: "Garantía retenida", stamp: "Estampilla", other: "Otro descuento" };

export function BankLine({ id }: { id: string }) {
  const { api, can, meta, refresh } = useApp();
  const navigate = useNavigate();
  const line = useData<Row>(`bank-lines/${id}`);
  const open = line.data ? line.data["status"] !== "matched" : false;
  const cands = useData<Candidates>(can("bank.match") && open ? `bank-lines/${id}/candidates` : null);
  const [chosen, setChosen] = useState<Option | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [manual, setManual] = useState("");
  const check = useSubmit(), confirm = useSubmit();

  async function look(invoice: { id: string; version: number }) {
    const p = await check.run([invoice.id, invoice.version, "ver"], (key) => api.run<"bank/matches/preview", Preview>("bank/matches/preview", { invoice_id: invoice.id, version: invoice.version, bank_line_ids: [id] } as never, { key }));
    setPreview(p);
  }
  async function apply() {
    if (!preview) return;
    const body = { invoice_id: preview.invoice.id, version: preview.invoice.version, allocations: preview.allocations };
    const r = await confirm.run(body, (key) => api.run("bank/matches/confirm", body as never, { key }));
    if (r) { announce("Abono aplicado."); void navigate(`/dinero/por-cobrar/${preview.invoice.id}`); }
  }
  async function link(o: Option) {
    const [path, body] = o.kind === "transfer" ? ["bank-lines/{id}/transfer", { other: o.id }] : ["bank-lines/{id}/link", { [o.kind]: o.id }];
    const r = await confirm.run([path, body], (key) => api.act(path as string, body as object, { on: line.data!, key }));
    if (r) { announce("Movimiento explicado."); setChosen(null); }
  }
  return (
    <Loaded query={line} what="el movimiento">{(l) => (
      <>
        <PageHead title={`${isIn(l) ? "Entraron" : "Salieron"} ${money(String(l["amount"]).replace("-", ""))}`} lead={`${day(l["date"])}. ${l["description"]}`} back={[{ to: "/dinero/bancos", label: "Bancos" }]}>
          <Actions row={l} resource="bank-lines" primary="" />
        </PageHead>
        <Facts items={[["Cuenta", l["bank_account__label"]], ["Referencia", l["reference"] || "Sin dato"], ["Estado", <Status value={l["status"]} label={meta.resources["bank-lines"]?.fields.find((f) => f.key === "status")?.choices?.find((c) => c.value === l["status"])?.label ?? l["status"]} />], ["Por explicar", <Money value={l["remaining"]} strong />]]} />
        <Problem error={check.error} />
        {open && can("bank.match") && !preview && (
          <Section title="¿Con qué corresponde?" note={cands.data?.note}>
            <Loaded query={cands} what="opciones">{(c) => <>
              {c.options.length > 0 && <Table caption="Opciones de cruce" rows={c.options} id={(o) => o.id} columns={[
                { key: "l", label: "Registro", render: (o) => <><strong>{o.label}</strong><br /><span className="small">{o.reasons.join(". ")}.</span></> },
                { key: "e", label: "Se esperaba", money: true, render: (o) => <Money value={o.expected} /> },
              ]} action={(o) => <Button kind={o.id === c.suggested ? "primary" : "plain"} busy={check.busy && chosen?.id === o.id} onClick={() => { setChosen(o); if (o.kind === "invoice") void look(o); }}>Revisar<span className="sr-only"> {o.label}</span></Button>} />}
              {isIn(l) && <div className="field"><label htmlFor="otra">Buscar otra factura</label><RefPicker resource="invoices" filters="&posted=true" value={manual} onChange={(v, row) => { setManual(v); if (row) void look(row); }} aria={{ id: "otra" }} /></div>}
              {chosen && chosen.kind !== "invoice" && <Notice title={`Unir con ${chosen.label}`} action={<><Button kind="primary" busy={confirm.busy} onClick={() => void link(chosen)}>Confirmar</Button><Button onClick={() => setChosen(null)}>Cancelar</Button></>}>{chosen.kind === "transfer" ? "Es un traslado entre tus cuentas. No cuenta como venta ni como gasto." : "El movimiento quedará como la prueba de que salió el dinero."}</Notice>}
              <Problem error={confirm.error} />
            </>}</Loaded>
          </Section>
        )}
        {preview && (
          <Section title={`Revisar el cruce con ${preview.invoice.label}`}>
            <Notice tone={isZero(preview.difference) ? "good" : "warn"} live title={isZero(preview.difference) ? undefined : "Pago incompleto"}>{preview.message}</Notice>
            <table className="sum"><tbody>
              <tr><th scope="row">Total de la factura</th><td><Money value={preview.invoice_total} /></td></tr>
              {Object.entries(preview.by_kind).map(([k, v]) => <tr key={k}><th scope="row">{KINDS[k] ?? k}</th><td><Money value={v} /></td></tr>)}
              <tr className="line"><th scope="row">La factura quedaría debiendo</th><td><Money value={preview.balance_after} strong /></td></tr>
            </tbody></table>
            {Object.values(preview.errors).map((e) => <Notice key={e} tone="error">{e}</Notice>)}
            <Problem error={confirm.error} />
            <p className="small">Al confirmar baja el saldo de la factura y se crea su asiento. El extracto no cambia y puedes deshacer el cruce.</p>
            <div className="form-foot"><Button kind="primary" busy={confirm.busy} disabled={Object.keys(preview.errors).length > 0} onClick={() => void apply()}>Aplicar el abono</Button><Button kind="quiet" onClick={() => { setPreview(null); setManual(""); void refresh(); }}>Elegir otra factura</Button></div>
          </Section>
        )}
        <Entries resource="bank-lines" id={id} />
        <Section title="Historial"><History resource="bank-lines" id={id} /></Section>
      </>
    )}</Loaded>
  );
}
const isIn = (l: Row) => !String(l["amount"]).startsWith("-");
