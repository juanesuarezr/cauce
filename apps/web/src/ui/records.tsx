import { useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { ApiError } from "../api";
import { LISTS, applies, listOf, routeOf, useApp, useData, useSubmit } from "../app";
import { day, decimal, moment, money, percent, plural } from "../format";
import type { Action, Field, Page, ResourceMeta, Row, Meta } from "../types";
import { Button, Dialog, Empty, Facts, Icon, Loaded, Menu, Money, Notice, PageHead, Problem, Section, Status, Table, Tabs, announce, useNarrow, type Column } from "./base";
import { CreateDialog, RecordForm } from "./form";

// --- Values ------------------------------------------------------------------------------------------------------------
export function Value({ field, row }: { field: Field; row: Row }) {
  const v = row[field.key];
  if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) return <span className="none">Sin dato</span>;
  switch (field.type) {
    case "money": return <Money value={v} />;
    case "decimal": return <span className="num">{decimal(v)}</span>;
    case "date": return <>{day(v)}</>;
    case "datetime": return <>{moment(v)}</>;
    case "boolean": return <>{v ? "Sí" : "No"}</>;
    case "choice": {
      const label = field.choices?.find((c) => c.value === v)?.label ?? String(v);
      return /status|state|decision/.test(field.key) ? <Status value={v} label={label} /> : <>{label}</>;
    }
    case "ref": return field.resource && field.resource !== "members" ? <Link to={routeOf(field.resource, v)}>{row[`${field.key}__label`] ?? "Abrir"}</Link> : <>{row[`${field.key}__label`] ?? v}</>;
    case "refs": return <People ids={v} />;
    case "json": return <Plain value={v} />;
    default: return <>{String(v)}</>;
  }
}
function People({ ids }: { ids: number[] }) {
  const { meta } = useApp();
  return <>{ids.map((id) => meta.people.find((p) => p.id === id)?.label ?? id).join(", ")}</>;
}

const WORDS: Record<string, string> = {
  subtotal: "Subtotal", total: "Total", vat: "IVA", amount: "Valor", quantity: "Cantidad", price: "Valor unitario", concept: "Concepto", unit: "Unidad",
  capability_label: "Alcance", staff_base: "Costo del personal", staff_loaded: "Personal con factor", direct: "Costos directos", profit: "Utilidad",
  reimbursable: "Reembolsables", margin_on_sales: "Margen sobre la venta", markup_on_cost: "Recargo sobre el costo", description: "Descripción", kind: "Tipo",
  account: "Cuenta", debit: "Débito", credit: "Crédito", party: "Tercero", project: "Proyecto", memo: "Nota", order: "Orden", unit_price: "Valor unitario",
  balance: "Saldo", difference: "Diferencia", masked: "Cuenta", remaining: "Falta", our_share: "Nuestra parte", uses: "Veces usada", samples: "Muestras",
  pending: "Pendientes", accepted: "Aceptadas", rejected: "Rechazadas", missing: "No llegaron", campaigns: "Campañas", value: "Valor", claimed: "Cobrado en actas",
  employees: "Personas", earnings: "Devengado", deductions: "Deducciones", net: "Neto a pagar", employer: "Aportes de la empresa", provisions: "Provisiones",
  cost: "Costo total", people: "Personas", support: "Soporte", percent: "Participación", share: "Parte", name: "Nombre", label: "Concepto", weight: "Peso",
  members: "Integrantes", warnings: "Por revisar", to_review: "Por revisar", date_label: "Fecha", file: "Archivo", example_errors: "Casos de prueba con error",
  document: "Documento", conformity: "Conformidad", income: "Ingresos",
};
const MONEY = /amount|total|balance|price|debit|credit|value|claimed|remaining|cost|staff_|direct|profit|reimburs|earnings|deductions|^net$|employer|provisions|^vat$|income|difference|our_share/;
const RATE = /margin|markup|percent/;
const SKIP = /(^|_)id$|included_in|^capability$|by_kind|^source/;

/** Computed values that come with a record, shown with words instead of internal names. */
export function Plain({ value, name = "" }: { value: unknown; name?: string }): ReactNode {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Sí" : "No";
  if (typeof value !== "object") {
    const s = String(value);
    if (RATE.test(name) && /^-?\d+(\.\d+)?$/.test(s)) return percent(s);
    if (MONEY.test(name) && /^-?\d+\.\d{2}$/.test(s)) return <Money value={s} />;
    return /^-?\d+\.\d+$/.test(s) ? decimal(s) : s;
  }
  if (Array.isArray(value)) {
    if (!value.length) return "—";
    if (typeof value[0] !== "object") return value.join(", ");
    const keys = Object.keys(value[0]).filter((k) => !SKIP.test(k) && value.some((r) => r[k] !== null && r[k] !== "" && typeof r[k] !== "object"));
    const columns: Column<Row>[] = keys.map((k) => ({ key: k, label: WORDS[k] ?? k, money: MONEY.test(k), render: (r) => <Plain value={r[k]} name={k} /> }));
    return <Table rows={value as Row[]} columns={columns} id={(_, i) => String(i)} caption={WORDS[name] ?? "Detalle"} />;
  }
  const entries = Object.entries(value).filter(([k, v]) => !SKIP.test(k) && v !== null && v !== "" && !(Array.isArray(v) && !v.length));
  const flat = entries.filter(([, v]) => typeof v !== "object" || (Array.isArray(v) && typeof v[0] !== "object"));
  const deep = entries.filter((e) => !flat.includes(e));
  return <>{flat.length > 0 && <Facts items={flat.map(([k, v]) => [WORDS[k] ?? k, <Plain value={v} name={k} />])} />}{deep.map(([k, v]) => <div key={k} className="deep">{WORDS[k] && <h3>{WORDS[k]}</h3>}<Plain value={v} name={k} /></div>)}</>;
}

// --- Actions -------------------------------------------------------------------------------------------------------------
const SUPPORT = /reason|evidence|proof|receipt/;

/** What changes, how much is at stake, which document supports it and what leaves the program. */
export function ActionDialog({ action, row, onClose, onDone, initial }: { action: Action; row: Row; onClose: () => void; onDone?: (result: Row) => void; initial?: Record<string, unknown> }) {
  const { api, refresh } = useApp();
  const amount = row["total"] ?? row["amount"] ?? row["detail"]?.expected_cash;
  return (
    <Dialog title={action.label} onClose={onClose}>
      <Facts items={[
        ["Registro", row.label],
        ...(amount ? [["Valor en juego", <Money value={amount} strong />] as [string, ReactNode]] : []),
        ["Qué cambia", action.effect],
        ["Fuera de Cauce", "No se envía ningún mensaje ni se mueve dinero."],
      ]} />
      <RecordForm fields={action.fields} initial={{ date: "", ...initial }} submit={action.label} onCancel={onClose}
        danger={/reverse|discard|cancel|reject|write-off/.test(action.path)}
        onSubmit={async (v, key) => {
          const out = await api.act(action.path, v, { on: row, key });
          await refresh();
          announce(`Listo: ${action.label.toLowerCase()}.`);
          onDone?.(out);
          onClose();
        }}>
        {action.fields.some((f) => SUPPORT.test(f.key)) && <p className="small">Lo que escribas queda en el historial con tu nombre y la fecha.</p>}
      </RecordForm>
    </Dialog>
  );
}

/** Undoing work is never the green button. */
const UNDO = /reverse|undo|void|cancel|discard|reject|reopen|revoke|pause|terminate|return|end$|loss/;

export function Actions({ row, resource, hide = [], primary, initial }: { row: Row; resource: string; hide?: string[]; primary?: string; initial?: Record<string, Record<string, unknown>> }) {
  const info = useApp().meta.resources[resource];
  const [open, setOpen] = useState<Action | null>(null);
  const list = (info?.actions ?? []).filter((a) => applies(a.when, row) && !hide.includes(a.path));
  if (!list.length) return null;
  const main = primary === "" ? undefined : list.find((a) => a.path === primary) ?? list.find((a) => Object.keys(a.when).length > 0 && !UNDO.test(a.path));
  const others = list.filter((a) => a !== main);
  return (
    <>
      {main && <Button kind="primary" onClick={() => setOpen(main)} data-help="accion-principal">{main.label}</Button>}
      {others.length > 0 && (
        <Menu summary={<summary className="btn plain">Más acciones</summary>}>
          {others.map((a) => <button key={a.path} type="button" onClick={(e) => { (e.currentTarget.closest("details") as HTMLDetailsElement).open = false; setOpen(a); }}>{a.label}</button>)}
        </Menu>
      )}
      {open && <ActionDialog action={open} row={row} initial={initial?.[open.path]} onClose={() => setOpen(null)} />}
    </>
  );
}

// --- Editing, with a fair answer when someone else changed the record --------------------------------------------------------
export function EditDialog({ resource, row, onClose }: { resource: string; row: Row; onClose: () => void }) {
  const { api, meta, refresh } = useApp();
  const info = meta.resources[resource]!;
  const [clash, setClash] = useState<{ mine: Record<string, unknown>; now: Row } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const finish = async () => { await refresh(); announce("Cambios guardados."); onClose(); };
  if (clash) {
    const changed = info.fields.filter((f) => f.key in clash.mine);
    return (
      <Dialog title="Este registro cambió mientras lo editabas" onClose={onClose} wide>
        <p>Compara y decide. Lo que escribiste no se ha perdido.</p>
        <Problem error={error} />
        <Table caption="Comparación de cambios" rows={changed} id={(f) => f.key} columns={[
          { key: "f", label: "Dato", render: (f) => f.label },
          { key: "now", label: "Guardado ahora", render: (f) => <Value field={f} row={clash.now} /> },
          { key: "mine", label: "Lo que escribiste", render: (f) => <Value field={f} row={{ ...clash.now, [`${f.key}__label`]: undefined, ...clash.mine } as Row} /> },
        ]} />
        <div className="form-foot">
          <Button kind="primary" onClick={() => api.edit(resource, clash.now, clash.mine).then(finish, setError)}>Guardar lo que escribí</Button>
          <Button onClick={() => void finish()}>Conservar lo guardado</Button>
        </div>
      </Dialog>
    );
  }
  return (
    <Dialog title={`Editar ${info.singular}`} onClose={onClose} wide>
      <RecordForm partial fields={info.fields.filter((f) => f.editable)} initial={row} submit="Guardar cambios" onCancel={onClose} draftKey={`editar-${resource}-${row.id}`}
        onSubmit={async (v) => {
          if (!Object.keys(v).length) return onClose();
          try { await api.edit(resource, row, v); await finish(); }
          catch (e) {
            if (e instanceof ApiError && e.code === "version_conflict") setClash({ mine: v, now: await api.get(`${resource}/${row.id}`) });
            else throw e;
          }
        }} />
    </Dialog>
  );
}

// --- Lists ---------------------------------------------------------------------------------------------------------------------
export function columnsFor(info: ResourceMeta, resource: string, keys = info.list_fields, narrow = false): Column<Row>[] {
  const fields = keys.map((k) => info.fields.find((f) => f.key === k)).filter((f): f is Field => Boolean(f));
  const [first, ...rest] = fields;
  return [
    { key: first?.key ?? "label", label: first?.label ?? info.singular, render: (r) => <Link to={routeOf(resource, r.id)}>{!narrow && first && first.type !== "ref" && first.type !== "choice" && r[first.key] ? <Value field={first} row={r} /> : r.label}</Link> },
    ...rest.map((f) => ({ key: f.key, label: f.label, money: f.type === "money" || f.type === "decimal", brief: /^(status|state)$/.test(f.key) || (/^(due_date|deadline|end)$/.test(f.key) && ("named" as const)), render: (r: Row) => <Value field={f} row={r} /> })),
  ];
}

/** Filters, order and page live in the address, so going back finds the same view. */
export function RecordList({ resource, fixed = {}, embedded, columns, hideCreate }: { resource: string; fixed?: Record<string, string>; embedded?: boolean; columns?: Column<Row>[]; hideCreate?: boolean }) {
  const { meta, advanced, api, refresh, can } = useApp();
  const navigate = useNavigate();
  const info = meta.resources[resource];
  const [params, setParams] = useSearchParams();
  const narrow = useNarrow();
  const [creating, setCreating] = useState(false);
  const [filtering, setFiltering] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [local, setLocal] = useState<Record<string, string>>({});
  const saved = useData<{ data: { views?: { name: string; query: string }[]; columns?: string[] } | null }>(info && advanced && !embedded ? `drafts/vista-${resource}` : null);
  const get = (k: string) => (embedded ? local[k] : params.get(k)) ?? "";
  const set = (changes: Record<string, string>) => {
    const next = { ...(embedded ? local : Object.fromEntries(params)), page: "", ...changes };
    const kept = Object.fromEntries(Object.entries(next).filter(([, v]) => v !== ""));
    embedded ? setLocal(kept) : setParams(kept, { replace: true });
  };
  const own = Object.fromEntries((info?.filters ?? []).map((k) => [k, get(k)]).filter(([, v]) => v));
  const q = new URLSearchParams({ ...own, ...fixed, ...(get("q") ? { q: get("q") } : {}), ...(get("sort") ? { sort: get("sort") } : {}), page: get("page") || "1", ...(embedded ? { page_size: "10" } : {}) });
  const list = useData<Page>(info ? `${resource}?${q}` : null);
  if (!info) return <Notice tone="warn" title="Tu perfil no puede ver esta lista">Pide el permiso a quien administra las personas de tu empresa.</Notice>;
  const filters = info.filters.filter((k) => !(k in fixed)).map((k) => info.fields.find((f) => f.key === k)).filter((f): f is Field => Boolean(f) && ["choice", "boolean"].includes(f!.type));
  const chosen = saved.data?.data?.columns;
  const shown = columns ?? columnsFor(info, resource, (advanced && chosen) || info.list_fields, narrow).filter((c) => !(c.key in fixed));
  const filtered = Boolean(get("q") || Object.keys(own).length);
  const store = (data: object) => void api.put(`drafts/vista-${resource}`, { ...(saved.data?.data ?? {}), ...data }).then(refresh);
  const batch = advanced ? info.actions.filter((a) => a.fields.every((f) => !f.required) && Object.keys(a.when).length) : [];
  const bare = list.data?.results.length === 0 && !filtered; // nothing to filter yet
  const active = Object.keys(own).length + (get("sort") ? 1 : 0);
  const clear = <Button kind="quiet" onClick={() => (embedded ? setLocal({}) : setParams({}, { replace: true }))}>Quitar filtros</Button>;
  const selects = (
    <>
    {filters.map((f) => (
      <label key={f.key} className="inline-field"><span>{f.label}</span>
        <select value={get(f.key)} onChange={(e) => set({ [f.key]: e.target.value })}>
          <option value="">Todos</option>
          {f.type === "boolean" ? <><option value="true">Sí</option><option value="false">No</option></> : f.choices?.filter((c) => c.value).map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      </label>
    ))}
    {!embedded && <label className="inline-field"><span>Ordenar</span>
      <select value={get("sort")} onChange={(e) => set({ sort: e.target.value })}>
        <option value="">Orden habitual</option>
        {info.list_fields.map((k) => info.fields.find((f) => f.key === k)).filter((f): f is Field => Boolean(f) && f!.type !== "refs").flatMap((f) => [<option key={f.key} value={f.key}>{f.label}, de menor a mayor</option>, <option key={`-${f.key}`} value={`-${f.key}`}>{f.label}, de mayor a menor</option>])}
      </select></label>}
    </>
  );
  return (
    <div className="record-list">
      {!bare && <div className="filters" role="search" aria-label={`Filtrar ${info.label.toLowerCase()}`}>
        {info.search && <SearchBox key={get("q")} value={get("q")} onSearch={(v) => set({ q: v })} label={`Buscar en ${info.label.toLowerCase()}`} />}
        {narrow ? (filters.length > 0 || !embedded) && <Button className="filter-btn" onClick={() => setFiltering(true)}><Icon name="filtrar" />Filtrar{active > 0 && <span className="count">{active}</span>}</Button> : selects}
        {filtered && !narrow && clear}
        {info.can_create && !hideCreate && <Button kind={embedded || narrow ? "plain" : "primary"} className="add" onClick={() => setCreating(true)} data-help="crear">Crear {info.singular}</Button>}
      </div>}
      {filtering && <Dialog title="Filtrar y ordenar" onClose={() => setFiltering(false)}><div className="form">{selects}</div><div className="form-foot"><Button kind="primary" onClick={() => setFiltering(false)}>Ver {list.data ? plural(list.data.count, "registro", "registros") : "la lista"}</Button>{filtered && clear}</div></Dialog>}
      {advanced && !embedded && (
        <details className="tools"><summary>Herramientas de la lista</summary>
          <div className="actions">
            {(saved.data?.data?.views ?? []).map((v) => <Button key={v.name} onClick={() => setParams(new URLSearchParams(v.query))}>{v.name}</Button>)}
            {filtered && <Button onClick={() => store({ views: [...(saved.data?.data?.views ?? []), { name: `Filtro ${(saved.data?.data?.views?.length ?? 0) + 1}`, query: params.toString() }] })}>Guardar este filtro</Button>}
            {can("report.export") && ["csv", "xlsx"].map((f) => <a key={f} className="btn plain" href={`${api.base}export/resource/${resource}?format=${f}`} download>Exportar {f === "csv" ? "CSV" : "Excel"}</a>)}
          </div>
          <fieldset className="field"><legend>Columnas</legend><div className="options">
            {info.fields.filter((f) => !["json", "refs", "longtext"].includes(f.type)).map((f) => {
              const now = chosen ?? info.list_fields;
              return <label key={f.key} className="option"><input type="checkbox" checked={now.includes(f.key)} disabled={now[0] === f.key} onChange={(e) => store({ columns: e.target.checked ? [...now, f.key] : now.filter((k) => k !== f.key) })} />{f.label}</label>;
            })}</div></fieldset>
        </details>
      )}
      <Loaded query={list} what={info.label.toLowerCase()}>
        {(page) => page.results.length ? (
          <>
            {batch.length > 0 && !embedded && <Batch rows={page.results.filter((r) => picked.includes(r.id))} actions={batch} clear={() => setPicked([])} />}
            <Table rows={page.results} columns={shown} id={(r) => r.id} caption={info.label}
              action={batch.length > 0 && !embedded ? (r) => <label className="pick"><input type="checkbox" checked={picked.includes(r.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, r.id] : picked.filter((x) => x !== r.id))} /><span className="sr-only">Elegir {r.label}</span></label> : undefined} />
            <Pager page={page} go={(n) => { set({ page: String(n) }); }} noun={info.label.toLowerCase()} />
          </>
        ) : (
          <Empty title={filtered ? "Ningún registro coincide con estos filtros." : `Todavía no hay ${info.label.toLowerCase()}.`}>
            {filtered ? <Button onClick={() => (embedded ? setLocal({}) : setParams({}, { replace: true }))}>Quitar filtros</Button> : info.can_create && !hideCreate ? <Button kind={embedded ? "plain" : "primary"} data-help="crear" onClick={() => setCreating(true)}>Crear {info.singular}</Button> : null}
          </Empty>
        )}
      </Loaded>
      {creating && <CreateDialog resource={resource} fixed={fixed} onClose={() => setCreating(false)} onCreated={(r) => { void refresh(); announce(`Guardado: ${r.label}.`); if (!embedded) void navigate(routeOf(resource, r.id)); }} />}
    </div>
  );
}

export function SearchBox({ value, onSearch, label }: { value: string; onSearch: (v: string) => void; label: string }) {
  const [text, setText] = useState(value);
  return (
    <form className="searchbox" onSubmit={(e) => { e.preventDefault(); onSearch(text.trim()); }}>
      <label className="inline-field"><span>{label}</span><input type="search" enterKeyHint="search" placeholder="Buscar" value={text} onChange={(e) => { setText(e.target.value); if (!e.target.value) onSearch(""); }} /></label>
      <button className="btn plain" aria-label="Buscar"><Icon name="buscar" /><span>Buscar</span></button>
    </form>
  );
}

export function Pager({ page, go, noun }: { page: Pick<Page, "count" | "page" | "page_size">; go: (n: number) => void; noun: string }) {
  const last = Math.max(1, Math.ceil(page.count / page.page_size));
  if (last === 1) return <p className="small">{plural(page.count, "registro", "registros")}</p>;
  return (
    <nav className="pager" aria-label={`Páginas de ${noun}`}>
      <Button disabled={page.page <= 1} onClick={() => go(page.page - 1)}>Anterior</Button>
      <span>Página {page.page} de {last}. {plural(page.count, "registro", "registros")}</span>
      <Button disabled={page.page >= last} onClick={() => go(page.page + 1)}>Siguiente</Button>
    </nav>
  );
}

function Batch({ rows, actions, clear }: { rows: Row[]; actions: Action[]; clear: () => void }) {
  const { api, refresh } = useApp();
  const [result, setResult] = useState<string[]>([]);
  const [asking, setAsking] = useState<Action | null>(null);
  const possible = actions.filter((a) => rows.length > 0 && rows.every((r) => applies(a.when, r)));
  if (!rows.length && !result.length) return null;
  async function apply(a: Action) {
    const out: string[] = [];
    for (const r of rows) {
      try { await api.act(a.path, {}, { on: r, key: crypto.randomUUID() }); out.push(`${r.label}: listo.`); }
      catch (e) { out.push(`${r.label}: ${(e as Error).message}`); }
    }
    setResult(out); setAsking(null); clear(); await refresh();
  }
  return (
    <Notice live title={rows.length ? `${plural(rows.length, "registro elegido", "registros elegidos")}` : "Resultado"} action={rows.length ? possible.map((a) => <Button key={a.path} onClick={() => setAsking(a)}>{a.label}</Button>) : <Button onClick={() => setResult([])}>Entendido</Button>}>
      {rows.length > 0 && !possible.length && "No hay una acción que sirva para todos los elegidos."}
      {result.length > 0 && <ul>{result.map((r) => <li key={r}>{r}</li>)}</ul>}
      {asking && <Dialog title={asking.label} onClose={() => setAsking(null)}><p>{asking.effect}</p><ul>{rows.map((r) => <li key={r.id}>{r.label}</li>)}</ul><div className="form-foot"><Button kind="primary" onClick={() => void apply(asking)}>{asking.label} en {rows.length}</Button><Button kind="quiet" onClick={() => setAsking(null)}>Cancelar</Button></div></Dialog>}
    </Notice>
  );
}

// --- One record --------------------------------------------------------------------------------------------------------------------
interface HistoryEvent { id: number; at: string; actor: string; role: string; operation: string; reason: string; changes: Record<string, unknown>; label?: string }

const EVENTS: Record<string, string> = {
  "document.arrival": "Llegó un archivo", "attachment.add": "Agregó un soporte", "document.pdf": "Generó el PDF", "file.read": "Abrió un archivo", "import.revert": "Deshizo una importación",
  "bank.undo": "Deshizo un cruce del banco", "settlement.undo": "Deshizo un abono", "ledger.reverse": "Reversó un asiento", "period.close": "Cerró el mes", "period.reopen": "Reabrió el mes",
  "payment.approvals_void": "Se anularon las aprobaciones porque cambió el pago", "payment.returned": "El banco devolvió el pago", "external.notice": "Llegó un aviso del canal externo", "outputs.resume": "Reanudó las salidas",
  "automation.activate": "Activó una regla", "backup.create": "Creó una copia", "backup.schedule": "Cambió la copia automática", "company.create": "Creó la empresa", "company.export": "Descargó toda la información", "audit.export": "Descargó el historial", "report.export": "Exportó un informe",
  "delegation.create": "Dejó una suplencia", "delegation.revoke": "Terminó una suplencia", "user.login": "Entró", "assistant.connect": "Conectó un asistente", "assistant.disconnect": "Desconectó un asistente", "user.recover": "Recuperó su cuenta", "user.setup": "Creó su cuenta",
  "members/save": "Cambió permisos", profile: "Cambió datos de la empresa", "tasks/refresh": "Revisó las tareas", "from-document": "Creó el gasto desde el documento",
};
/** What an audit event means, in the words the screens use. */
export function describe(meta: Meta, op: string) {
  if (EVENTS[op]) return EVENTS[op];
  for (const r of Object.values(meta.resources)) { const a = r.actions.find((x) => x.path.replace("/{id}", "") === op); if (a) return a.label; }
  const [res, verb] = op.split(".");
  const name = meta.resources[res!]?.singular;
  if (verb === "create") return name ? `Creó: ${name}` : "Creó el registro";
  if (verb === "update") return name ? `Cambió datos: ${name}` : "Cambió datos";
  return "Actualizó el registro";
}

export function History({ resource, id }: { resource: string; id: string }) {
  const h = useData<{ results: HistoryEvent[] }>(`history/${resource}/${id}`);
  const { meta } = useApp();
  const info = meta.resources[resource];
  return (
    <Loaded query={h} what="el historial">
      {(d) => d.results.length ? (
        <ol className="history">{d.results.map((e) => (
          <li key={e.id}><strong>{describe(meta, e.operation)}</strong> <span className="small">{e.actor || "Cauce"}, {moment(e.at)}</span>
            {e.reason && <p>{e.reason}</p>}
            {Object.keys(e.changes ?? {}).length > 0 && <p className="small">{Object.entries(e.changes).map(([k, v]) => { const f = info?.fields.find((x) => x.key === k); return f && Array.isArray(v) ? `${f.label}: ${show(f, v[0])} → ${show(f, v[1])}` : null; }).filter(Boolean).join(". ")}</p>}
          </li>))}</ol>
      ) : <p className="small">Todavía no hay cambios anotados. El registro está como se creó.</p>}
    </Loaded>
  );
}
function show(f: Field, v: unknown): string {
  if (v === null || v === undefined || v === "" || v === "None") return "sin dato";
  if (f.type === "money") return money(String(v));
  if (f.type === "date") return day(String(v));
  if (f.type === "ref") return "otro registro";
  return f.choices?.find((c) => c.value === v)?.label ?? String(v);
}

interface Attached { id: number; file: number; name: string; purpose: string; by: string; at: string }
export function Attachments({ resource, row }: { resource: string; row: Row }) {
  const { api } = useApp();
  const files = useData<{ results: Attached[] }>(`attachments/${resource}/${row.id}`);
  const submit = useSubmit();
  async function add(list: FileList | null, purpose = "support") {
    for (const f of list ?? []) {
      const form = new FormData();
      form.set("file", f); form.set("purpose", purpose);
      await submit.run(f.name + f.size, () => api.upload(`attachments/${resource}/${row.id}`, form));
    }
  }
  return (
    <div>
      <Problem error={submit.error} />
      <ul className="files">{files.data?.results.map((f) => <li key={f.id}><a href={`${api.base}files/${f.file}`} target="_blank" rel="noreferrer">{f.name}</a> <span className="small">{f.by && `${f.by}, `}{moment(f.at)}</span></li>)}</ul>
      {files.data && !files.data.results.length && <p className="small">Todavía no hay archivos.</p>}
      <label className="btn plain file-btn">{submit.busy ? "Subiendo…" : "Agregar soporte"}<input type="file" className="sr-only" multiple onChange={(e) => { void add(e.target.files); e.target.value = ""; }} /></label>
    </div>
  );
}

/** Lists that point to this record: the claims of a project, the lines of an offer… */
export function useRelated(resource: string) {
  const { meta } = useApp();
  return Object.entries(meta.resources).flatMap(([name, r]) =>
    r.fields.filter((f) => f.type === "ref" && f.resource === resource && r.filters.includes(f.key)).map((f) => ({ key: `${name}.${f.key}`, resource: name, field: f.key, label: r.label })));
}

const PDF = new Set(["invoices", "claims", "offers", "lab-quotes", "payments"]);

export function RecordPage({ resource, id, back, children, extra, hideActions, primary, title, lead, tabs = [], hideFacts }: {
  resource: string; id: string; back?: { to: string; label: string }[]; children?: (row: Row) => ReactNode; extra?: (row: Row) => ReactNode;
  hideActions?: string[]; primary?: string | ((row: Row) => string); title?: (row: Row) => string; lead?: (row: Row) => ReactNode; tabs?: { key: string; label: string; render: (row: Row) => ReactNode }[]; hideFacts?: boolean;
}) {
  const { api, meta, advanced } = useApp();
  const info = meta.resources[resource];
  const record = useData<Row>(info ? `${resource}/${id}` : null);
  const related = useRelated(resource);
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState(false);
  const from = (useLocation().state as { from?: { to: string; label: string } } | null)?.from;
  if (!info) return <Notice tone="warn" title="Tu perfil no puede ver este registro">Pide el permiso a quien administra las personas de tu empresa.</Notice>;
  const tab = params.get("vista") ?? "resumen";
  const all = [{ key: "resumen", label: "Resumen" }, ...tabs, ...related, { key: "soportes", label: "Soportes" }, { key: "historial", label: "Historial" }];
  const rel = related.find((r) => r.key === tab);
  const own = (row: Row) => (typeof primary === "function" ? primary(row) : primary); // "" when the page brings its own main button
  return (
    <Loaded query={record} what="el registro">
      {(row) => (
        <>
          <PageHead title={title?.(row) ?? row.label} lead={lead?.(row)} back={[...(from ? [{ ...from, history: true }] : (back ?? [{ to: listOf(resource), label: info.label }]))]}>
            {own(row) === "" && extra?.(row)}
            <Actions row={row} resource={resource} hide={hideActions} primary={own(row)} />
            {own(row) !== "" && extra?.(row)}
            {row.can_edit && info.can_edit && <Button onClick={() => setEditing(true)}>Editar</Button>}
            {PDF.has(resource) && <a className="btn plain" href={`${api.base}pdf/${resource}/${row.id}`} target="_blank" rel="noreferrer">Ver PDF</a>}
          </PageHead>
          <Tabs tabs={all} value={tab} onChange={(k) => setParams(k === "resumen" ? {} : { vista: k }, { replace: true })} />
          {tab === "resumen" && (
            <>
              {children?.(row)}
              {!hideFacts && <Section title="Datos del registro"><Facts items={info.fields.filter((f) => f.type !== "json" || advanced).filter((f) => advanced || (row[f.key] !== null && row[f.key] !== "" && row[f.key] !== undefined)).map((f) => [f.label, <Value field={f} row={row} />])} /></Section>}
              {!children && info.extra.filter((k) => row[k] !== null && row[k] !== undefined && row[k] !== "").length > 0 && <Section title="Cálculos y detalle"><Plain value={Object.fromEntries(info.extra.map((k) => [k, row[k]]))} /></Section>}
            </>
          )}
          {tabs.find((t) => t.key === tab)?.render(row)}
          {rel && <Section title={rel.label}><RecordList key={rel.key} resource={rel.resource} fixed={{ [rel.field]: row.id }} embedded /></Section>}
          {tab === "soportes" && <Section title="Soportes" note="Los originales se guardan en tu equipo y no se modifican."><Attachments resource={resource} row={row} /></Section>}
          {tab === "historial" && <Section title="Historial de decisiones"><History resource={resource} id={row.id} /></Section>}
          {editing && <EditDialog resource={resource} row={row} onClose={() => setEditing(false)} />}
        </>
      )}
    </Loaded>
  );
}

export function ListPage({ resource, title, lead, children }: { resource: string; title?: string; lead?: string; children?: ReactNode }) {
  const info = useApp().meta.resources[resource];
  return (
    <>
      <PageHead title={title ?? info?.label ?? "Lista"} lead={lead ?? info?.help} back={LISTS[resource] ? undefined : [{ to: "/mas", label: "Más" }]}>{children}</PageHead>
      <RecordList key={resource} resource={resource} />
    </>
  );
}
