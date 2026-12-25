import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useApp, useData } from "../app";
import { day, money } from "../format";
import type { Field, Row } from "../types";
import { Button, Dialog, Facts, LinkButton, Loaded, Money, Notice, PageHead, Section, Table, announce, useNarrow } from "../ui/base";
import { RecordForm } from "../ui/form";
import { ActionDialog, Actions, History } from "../ui/records";

export interface Evidence {
  files: { id: number; name: string; mime: string; source: string }[];
  arrivals: { at: string; channel: string; name: string; repeated: boolean; by: string }[];
  fields: { field: string; value: string; source: string; locator: string; confidence: string; author: string; file: number | null }[];
  missing: Record<string, string>;
}
interface Suggestions { results: { field: string; value: string; label: string; reason: string }[]; notes: string[] }
interface Conflict { field: string; options: { value: string; sources: string[] }[] }

const NAMES: Record<string, string> = {
  issuer_name: "Quién emitió la factura", issuer_nit: "NIT de quien la emitió", number: "Número de factura", issue_date: "Fecha de la factura", due_date: "Fecha de vencimiento",
  subtotal: "Valor antes de impuestos", tax: "Valor del IVA", total: "Total de la factura", description: "Qué se compró", currency: "Moneda", cufe: "CUFE", customer_nit: "NIT de quien la recibe",
};
const ORDER = Object.keys(NAMES);
const SOURCES: Record<string, string> = { xml: "el XML de la factura", pdf: "el PDF", ocr: "la lectura de la imagen", person: "una corrección", image: "la imagen" };
const text = (field: string, v: string) => (["subtotal", "tax", "total"].includes(field) ? money(v) : field.endsWith("date") ? day(v) : v);

/** The original file next to the data that was read from it. */
export function Original({ files, focus, fields = [] }: { files: Evidence["files"]; focus?: Evidence["fields"][number]; fields?: Evidence["fields"] }) {
  const { api } = useApp();
  const [chosen, setChosen] = useState<number | null>(null);
  const seen = files.find((f) => f.mime === "application/pdf" || f.mime.startsWith("image/")) ?? files[0];
  const file = files.find((f) => f.id === (focus?.file ?? chosen)) ?? seen;
  const url = file && `${api.base}files/${file.id}`;
  const inert = useData<{ text: string }>(file && !(file.mime === "application/pdf" || file.mime.startsWith("image/")) && /xml|text|csv/.test(file.mime) ? `files/${file.id}?text=1` : null);
  const read = fields.filter((f) => f.file === file?.id && f.source === "xml" && NAMES[f.field]).sort((a, b) => ORDER.indexOf(a.field) - ORDER.indexOf(b.field));
  if (!file) return <p className="small">Este registro no tiene un archivo original.</p>;
  return (
    <div className="original">
      {files.length > 1 && <label className="inline-field"><span>Archivo</span><select value={file.id} onChange={(e) => setChosen(Number(e.target.value))}>{files.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select></label>}
      {file.mime === "application/pdf" ? <iframe title={`Documento original ${file.name}`} src={`${url}?inline=1`} />
        : file.mime.startsWith("image/") ? <img src={`${url}?inline=1`} alt={`Documento original ${file.name}`} />
        : inert.data ? <>
          {read.length > 0 && <Facts items={read.map((f) => [NAMES[f.field]!, text(f.field, f.value)])} />}
          <details open={Boolean(focus) || !read.length}><summary>Ver el archivo tal como llegó</summary><pre tabIndex={0} aria-label={`Contenido de ${file.name}`}><Highlight text={inert.data.text} mark={focus?.value ?? ""} /></pre></details></>
        : <p>Abre el archivo para verlo.</p>}
      <a href={url} download>Descargar {file.name}</a>
    </div>
  );
}
function Highlight({ text: t, mark }: { text: string; mark: string }) {
  const at = mark ? t.indexOf(mark) : -1;
  return at < 0 ? <>{t}</> : <>{t.slice(0, at)}<mark ref={(el) => el?.scrollIntoView?.({ block: "center" })}>{mark}</mark>{t.slice(at + mark.length)}</>;
}

export function DocumentPage({ id }: { id: string }) {
  const { api, can, refresh } = useApp();
  const navigate = useNavigate();
  const narrow = useNarrow();
  const doc = useData<Row>(`documents/${id}`);
  const evidence = useData<Evidence>(`documents/${id}/evidence`);
  const tips = useData<Suggestions>(can("document.review") ? `documents/${id}/suggestions` : null);
  const [viewing, setViewing] = useState(false);
  const [focus, setFocus] = useState<Evidence["fields"][number]>();
  return (
    <Loaded query={doc} what="el documento">{(d) => (
      <>
        <PageHead title={d.label} lead={d["status"] === "registered" ? "Ya se registró como gasto." : "Compara cada dato con el original. Corrige lo que no coincida."} back={[{ to: "/pendientes?ver=documentos", label: "Documentos" }]}>
          <Actions row={d} resource="documents" primary="" />
          {narrow && <Button onClick={() => { setFocus(undefined); setViewing(true); }}>Ver original</Button>}
        </PageHead>
        {d["bill"] && <Notice tone="good" action={<LinkButton to={`/dinero/gastos/${d["bill"].id}`}>Ver el gasto</LinkButton>}>Este documento sustenta: {d["bill"].label}.</Notice>}
        {d["status"] === "compare" && <Twin doc={d} />}
        {d["status"] === "discarded" && <Notice>Este documento se descartó. El archivo original se conserva.</Notice>}
        <Loaded query={evidence} what="el original">{(ev) => (
          <div className="side-by-side">
            {!narrow && <Section title="Documento original"><Original files={ev.files} focus={focus} fields={ev.fields} /></Section>}
            <div>
              {["review", "conflict"].includes(d["status"]) && can("document.review") && tips.data
                ? <Review doc={d} ev={ev} tips={tips.data} narrow={narrow} onDone={(bill) => { announce("Gasto guardado."); void refresh(); void navigate(`/dinero/gastos/${bill.id}`); }} submit={(v, key) => api.act(`documents/{id}/review`, v, { on: d, key })} />
                : <Section title="Datos leídos"><Facts items={Object.keys(NAMES).filter((k) => d[k]).map((k) => [NAMES[k]!, text(k, d[k])])} /></Section>}
              <Section title="De dónde salió cada dato" note="Pulsa un dato para verlo en el original.">
                <ul className="origins">{ev.fields.filter((f) => NAMES[f.field]).sort((a, b) => ORDER.indexOf(a.field) - ORDER.indexOf(b.field)).map((f, i) => (
                  <li key={i}><button type="button" className="link" onClick={() => { setFocus(f); if (narrow) setViewing(true); }}>{NAMES[f.field]}: {text(f.field, f.value)}</button> <span className="small">{f.source === "person" ? `Lo corrigió ${f.author}` : `Leído en ${SOURCES[f.source] ?? "el archivo"}`}{f.confidence === "low" ? ". Lectura dudosa, revísala" : ""}</span></li>
                ))}</ul>
              </Section>
              {ev.arrivals.length > 1 && <Section title="Veces que llegó"><ul className="plain-list">{ev.arrivals.map((a, i) => <li key={i}>{a.name} <span className="small">{day(a.at)}{a.by && `, ${a.by}`}{a.repeated && ". Repetido, no se creó otro gasto"}</span></li>)}</ul></Section>}
              <Section title="Historial"><History resource="documents" id={id} /></Section>
            </div>
            {viewing && <Dialog title="Documento original" wide onClose={() => setViewing(false)}><Original files={ev.files} focus={focus} fields={ev.fields} /></Dialog>}
          </div>
        )}</Loaded>
      </>
    )}</Loaded>
  );
}

function Twin({ doc }: { doc: Row }) {
  const other = useData<Row>(doc["possible_duplicate_of"] ? `documents/${doc["possible_duplicate_of"]}` : null);
  const { meta } = useApp();
  const [open, setOpen] = useState(false);
  const action = meta.resources["documents"]?.actions.find((a) => a.path === "documents/{id}/not-duplicate");
  if (!other.data) return null;
  const o = other.data;
  return (
    <Section title="Comparar facturas" note={`Se parece a una factura que ya se registró el ${day(o["created_at"])}. Compara los datos antes de decidir.`}>
      <Table caption="Comparación de facturas" rows={["issuer_name", "issuer_nit", "number", "issue_date", "total", "description"]} id={(k) => k} columns={[
        { key: "k", label: "Dato", render: (k) => NAMES[k] },
        { key: "a", label: "Esta factura", render: (k) => <>{text(k, doc[k] ?? "")}{doc[k] !== o[k] && <span className="small"> Distinto</span>}</> },
        { key: "b", label: "La que ya estaba", render: (k) => text(k, o[k] ?? "") },
      ]} />
      <div className="actions">
        <LinkButton to={`/documentos/${o.id}`}>Abrir la anterior</LinkButton>
        {action && <Button onClick={() => setOpen(true)}>Son facturas distintas</Button>}
      </div>
      {open && action && <ActionDialog action={action} row={doc} onClose={() => setOpen(false)} />}
    </Section>
  );
}

function Review({ doc, ev, tips, narrow, submit, onDone }: { doc: Row; ev: Evidence; tips: Suggestions; narrow: boolean; submit: (v: object, key: string) => Promise<Row>; onDone: (bill: Row) => void }) {
  const { meta, advanced } = useApp();
  const conflicts = (doc["conflicts"] ?? []) as Conflict[];
  const at = narrow ? "en Ver original" : "a la izquierda";
  const hint = (k: string) => {
    if (ev.missing[k]) return doc[k] ? ev.missing[k]! : `No pudimos leer este dato. El documento original está ${at}.`;
    if (k === "tax" && !doc[k]) return `No pudimos leer el valor del IVA. El documento original está ${at}.`;
    const low = ev.fields.find((f) => f.field === k && f.confidence === "low");
    return low ? `Lectura dudosa. Compárala con el original, ${at}.` : "";
  };
  const field = (key: string, type: Field["type"], required = false, more: Partial<Field> = {}): Field => ({ key, label: NAMES[key] ?? key, type, required, editable: true, help: hint(key), ...more });
  const clash = conflicts.map((c) => c.field);
  const project = tips.results.find((r) => r.field === "project");
  const fields: Field[] = [
    ...(["issuer_name", "issuer_nit", "number"] as const).map((k) => field(k, "text", true)),
    field("issue_date", "date", true), field("due_date", "date"),
    field("subtotal", "money"), field("tax", "money"), field("total", "money", true),
    field("description", "text", true),
    ...(meta.resources["projects"] ? [field("project", "ref", false, { label: "Proyecto que asume este gasto", resource: "projects", help: project?.reason ?? "Déjalo vacío si es un gasto de la oficina." })] : []),
    ...(meta.resources["lab-orders"] ? [field("order", "ref", false, { label: "Orden de laboratorio", resource: "lab-orders", help: "Solo si el gasto es de una orden." })] : []),
    ...(meta.resources["cost-centers"] ? [field("cost_center", "ref", false, { label: "Centro de costo", resource: "cost-centers", help: "El área de la empresa que hizo el gasto." })] : []),
    ...(advanced ? [
      ...(meta.resources["accounts"] ? [field("account", "ref", false, { label: "Cuenta contable", resource: "accounts", help: "" })] : []),
      field("vat_deductible", "boolean", false, { label: "El IVA se puede descontar", help: "" }),
      field("withholding", "money", false, { label: "Retención que vas a practicar", help: "" }),
      field("withholding_support", "text", false, { label: "Sustento de la retención", help: "" }),
    ] : []),
    field("no_order_reason", "text", false, { label: "Por qué no hubo orden de compra", help: "Escríbelo si tu empresa la exige." }),
    ...(conflicts.length ? [field("reason", "longtext", true, { label: "Por qué elegiste estos valores", help: "Los soportes no coinciden y queremos recordar tu decisión." })] : []),
  ].map((f) => {
    const c = conflicts.find((x) => x.field === f.key);
    return c ? { ...f, type: "choice" as const, required: true, help: "Los archivos no dicen lo mismo. Elige el correcto.", choices: c.options.map((o) => ({ value: o.value, label: `${text(f.key, o.value)}, según ${o.sources.map((s) => SOURCES[s] ?? s).join(" y ")}` })) } : f;
  });
  const initial = { ...doc, ...Object.fromEntries(clash.map((k) => [k, ""])), project: doc["suggested_project"] ?? project?.value ?? "", project__label: doc["suggested_project__label"] ?? project?.label };
  return (
    <Section title="Revisa los datos" note="Al guardar se crea un gasto en borrador. Todavía no se contabiliza ni se paga.">
      {conflicts.length > 0 && <Notice tone="warn" title="Los soportes no coinciden">Elige el valor correcto en {conflicts.map((c) => (NAMES[c.field] ?? c.field).toLowerCase()).join(", ")}.</Notice>}
      {tips.notes.map((n) => <Notice key={n}>{n}</Notice>)}
      {doc["total"] && <p>Total leído: <Money value={doc["total"]} strong /></p>}
      <div data-help="revisar-datos"><RecordForm fields={fields} initial={initial} submit="Guardar el gasto" draftKey={`documento-${doc.id}`} onSubmit={async (v, key) => onDone(await submit({ ...v, submit: false }, key))} /></div>
      <p className="small">¿No es un gasto de tu empresa? Usa «Más acciones» y descártalo. <Link to="/pendientes">Volver sin guardar</Link></p>
    </Section>
  );
}
