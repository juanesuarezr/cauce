import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useApp, useData, useSubmit } from "../app";
import { moment, plural } from "../format";
import type { Page, Row } from "../types";
import { Button, Dialog, Empty, Loaded, Notice, PageHead, Problem, Section, Status, Table, Tabs, announce } from "../ui/base";
import { FieldShell, Input } from "../ui/form";
import { Actions, Pager } from "../ui/records";

interface Choice { value: string; label: string }
interface Catalog {
  triggers: { key: string; label: string; fields: { key: string; label: string; type: string; choices: Choice[] }[] }[];
  operators: Record<string, { key: string; label: string }[]>;
  actions: { key: string; label: string; triggers: string[]; params: { key: string; label: string; type: string }[] }[];
  roles: Choice[];
  templates: { name: string; trigger: string; conditions: Cond[]; action: string; params: Record<string, string> }[];
}
interface Cond { field: string; op: string; value: string }
interface Draft { name: string; trigger: string; conditions: Cond[]; action: string; params: Record<string, string> }
interface Log { id: number; at: string; rule: string; event: string; label: string; state: string; result: string; route: string; needs_approval: boolean }

const STATE: Record<string, string> = { done: "Hecho", skipped: "No aplicó", exception: "Necesita revisión", failed: "Falló", held: "En espera", waiting: "Espera aprobación", queued: "En cola", approval: "Espera aprobación" };

export function AutomationsPage() {
  const { can } = useApp();
  const [params, setParams] = useSearchParams();
  const tab = params.get("ver") ?? "reglas";
  const catalog = useData<Catalog>("automation-catalog");
  const [editing, setEditing] = useState<{ rule?: Row; from?: Draft } | null>(null);
  return (
    <>
      <PageHead title="Automatizaciones" lead="Reglas que preparan trabajo por ti. Nunca pagan, firman ni envían nada fuera de Cauce." back={[{ to: "/mas", label: "Más" }]}>
        {can("rule.write") && <Button kind="primary" onClick={() => setEditing({})}>Crear una regla</Button>}
      </PageHead>
      <Tabs tabs={[{ key: "reglas", label: "Reglas" }, { key: "historial", label: "Qué han hecho" }]} value={tab} onChange={(k) => setParams(k === "reglas" ? {} : { ver: k }, { replace: true })} />
      <Loaded query={catalog} what="las reglas">{(c) => tab === "reglas" ? <Rules catalog={c} edit={setEditing} /> : <Logs />}</Loaded>
      {editing && catalog.data && <Editor catalog={catalog.data} rule={editing.rule} from={editing.from} onClose={() => setEditing(null)} />}
    </>
  );
}

function sentence(c: Catalog, r: Draft) {
  const t = c.triggers.find((x) => x.key === r.trigger);
  const a = c.actions.find((x) => x.key === r.action);
  const then = a ? ` Entonces: ${a.label.toLowerCase()}.` : "";
  const when = r.conditions.map((k) => { const f = t?.fields.find((x) => x.key === k.field); return `${f?.label.toLowerCase()} ${Object.values(c.operators).flat().find((o) => o.key === k.op)?.label} ${f?.choices.find((x) => x.value === k.value)?.label ?? k.value}`; });
  return `Cuando: ${t?.label.toLowerCase() ?? "…"}${when.length ? `, y ${when.join(", y ")}` : ""}.${then}`;
}

function Rules({ catalog, edit }: { catalog: Catalog; edit: (v: { rule?: Row; from?: Draft }) => void }) {
  const { can } = useApp();
  const list = useData<Page>("automations?page_size=100");
  return (
    <Loaded query={list}>{(d) => {
      const part = (title: string, rows: Row[], note?: string) => (
        <Section title={title} note={note}>{rows.length ? <ul className="rules">{rows.map((r) => (
          <li key={r.id}><div><strong>{r["name"]}</strong> <Status value={r["status"]} label={r["status"] === "active" ? "Activa" : r["status"] === "paused" ? "En pausa" : "Borrador"} /><p className="small">{sentence(catalog, r as unknown as Draft)}</p></div>
            <div className="actions"><Actions row={r} resource="automations" />{!r["builtin"] && can("rule.write") && <Button onClick={() => edit({ rule: r })}>Editar</Button>}<Link to={`/automatizaciones?ver=historial&regla=${r.id}`}>Ver historial</Link></div></li>
        ))}</ul> : <Empty title="Todavía no has creado reglas propias." />}</Section>
      );
      return (
        <>
          {part("Tus reglas", d.results.filter((r) => !r["builtin"]))}
          {can("rule.write") && <Section title="Ideas para empezar"><ul className="plain-list">{catalog.templates.map((t) => <li key={t.name}><span>{t.name}</span><Button onClick={() => edit({ from: t })}>Usar</Button></li>)}</ul></Section>}
          {part("Incluidas en Cauce", d.results.filter((r) => r["builtin"]), "Vienen listas. Puedes ponerlas en pausa.")}
        </>
      );
    }}</Loaded>
  );
}

function Editor({ catalog, rule, from, onClose }: { catalog: Catalog; rule?: Row; from?: Draft; onClose: () => void }) {
  const { api } = useApp();
  const start = (rule as unknown as Draft) ?? from;
  const [d, setD] = useState<Draft>({ name: start?.name ?? "", trigger: start?.trigger ?? "", conditions: start?.conditions ?? [], action: start?.action ?? "", params: start?.params ?? {} });
  const [seen, setSeen] = useState<{ examined: number; affected: number; sample: { label?: string }[] | string[] } | null>(null);
  const submit = useSubmit();
  const trigger = catalog.triggers.find((t) => t.key === d.trigger);
  const actions = catalog.actions.filter((a) => a.triggers.includes(d.trigger));
  const action = actions.find((a) => a.key === d.action);
  const change = (x: Partial<Draft>) => { setD({ ...d, ...x }); setSeen(null); };
  const cond = (i: number, x: Partial<Cond>) => change({ conditions: d.conditions.map((c, n) => (n === i ? { ...c, ...x } : c)) });
  const errors = submit.error?.fields ?? {};
  const body = { name: d.name, trigger: d.trigger, conditions: d.conditions, action: d.action, params: d.params };
  return (
    <Dialog title={rule ? "Editar la regla" : "Crear una regla"} wide onClose={onClose}>
      <Problem error={submit.error} />
      <form className="form" noValidate onSubmit={(e) => { e.preventDefault(); void submit.run(["ver", body], (key) => api.act<NonNullable<typeof seen>>("automation-preview", body, { key })).then((r) => r && setSeen(r)); }}>
        <FieldShell id="regla-nombre" label="Nombre de la regla" required error={errors["name"]}><input id="regla-nombre" value={d.name} onChange={(e) => change({ name: e.target.value })} /></FieldShell>
        <FieldShell id="regla-cuando" label="Cuando" required error={errors["trigger"]}><select id="regla-cuando" value={d.trigger} onChange={(e) => change({ trigger: e.target.value, conditions: [], action: "", params: {} })}><option value="">Elige qué debe pasar</option>{catalog.triggers.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select></FieldShell>
        {trigger && trigger.fields.length > 0 && (
          <fieldset className="field rows"><legend>Solo si <span className="optional">(opcional)</span></legend>
            {d.conditions.map((c, i) => {
              const f = trigger.fields.find((x) => x.key === c.field);
              const ops = catalog.operators[f?.type ?? "text"] ?? catalog.operators["text"] ?? [];
              return (
                <div key={i} className="row-edit" role="group" aria-label={`Condición ${i + 1}`}>
                  <FieldShell id={`dato-${i}`} label="Dato" required><select id={`dato-${i}`} value={c.field} onChange={(e) => cond(i, { field: e.target.value, op: "", value: "" })}><option value="">Elige</option>{trigger.fields.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</select></FieldShell>
                  <FieldShell id={`comparar-${i}`} label="Comparación" required><select id={`comparar-${i}`} value={c.op} onChange={(e) => cond(i, { op: e.target.value })}><option value="">Elige</option>{ops.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}</select></FieldShell>
                  {f && <Input field={{ key: "value", label: "Valor", type: f.type === "choice" ? "choice" : f.type === "date" ? "date" : "text", required: true, editable: true, help: f.type === "money" ? "Solo números, sin puntos." : "", choices: f.choices }} value={c.value} onChange={(v) => cond(i, { value: String(v) })} />}
                  <Button kind="quiet" onClick={() => change({ conditions: d.conditions.filter((_, n) => n !== i) })}>Quitar</Button>
                </div>
              );
            })}
            {errors["conditions"] && <p className="field-error">{errors["conditions"]}</p>}
            <Button onClick={() => change({ conditions: [...d.conditions, { field: "", op: "", value: "" }] })}>Agregar condición</Button>
          </fieldset>
        )}
        {trigger && <FieldShell id="regla-accion" label="Entonces" required error={errors["action"]}><select id="regla-accion" value={d.action} onChange={(e) => change({ action: e.target.value, params: {} })}><option value="">Elige qué hacer</option>{actions.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}</select></FieldShell>}
        {action?.params.map((p) => p.type === "role"
          ? <FieldShell key={p.key} id={`p-${p.key}`} label={p.label} required><select id={`p-${p.key}`} value={d.params[p.key] ?? ""} onChange={(e) => change({ params: { ...d.params, [p.key]: e.target.value } })}><option value="">Elige</option>{catalog.roles.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}</select></FieldShell>
          : <FieldShell key={p.key} id={`p-${p.key}`} label={p.label} required error={errors[p.key]}><input id={`p-${p.key}`} value={d.params[p.key] ?? ""} onChange={(e) => change({ params: { ...d.params, [p.key]: e.target.value } })} /></FieldShell>)}
        {d.action && <p>{sentence(catalog, d)}</p>}
        {seen && <Notice live title={`Afectaría a ${plural(seen.affected, "registro", "registros")} de ${seen.examined} revisados`}>Es una simulación con tus datos actuales. Nada cambió. {seen.sample.length > 0 && <ul>{seen.sample.slice(0, 5).map((s, i) => <li key={i}>{typeof s === "string" ? s : s.label}</li>)}</ul>}</Notice>}
        <div className="form-foot">
          <button className={`btn ${seen ? "plain" : "primary"}`} disabled={submit.busy || !d.action || !d.name}>Probar con mis datos</button>
          {seen && <Button kind="primary" busy={submit.busy} onClick={() => void submit.run(["guardar", body], (key) => rule ? api.edit("automations", rule, body) : api.create("automations", body, key)).then((r) => { if (r) { announce("Regla guardada como borrador. Actívala cuando quieras."); onClose(); } })}>Guardar como borrador</Button>}
          <Button kind="quiet" onClick={onClose}>Cancelar</Button>
        </div>
      </form>
    </Dialog>
  );
}

function Logs() {
  const { api, can } = useApp();
  const [params, setParams] = useSearchParams();
  const rule = params.get("regla") ?? "", state = params.get("estado") ?? "", page = params.get("page") ?? "1";
  const logs = useData<Page<Log>>(`automation-logs?${new URLSearchParams({ ...(rule && { rule }), ...(state && { state }), page })}`);
  const submit = useSubmit();
  const set = (k: string, v: string) => { const n = new URLSearchParams(params); v ? n.set(k, v) : n.delete(k); setParams(n, { replace: true }); };
  const act = (l: Log, verb: "retry" | "approve") => void submit.run([l.id, verb], (key) => api.act(`automation-logs/${l.id}/${verb}`, {}, { key })).then((r) => r && announce("Listo."));
  return (
    <>
      <div className="filters">
        <label className="inline-field"><span>Resultado</span><select value={state} onChange={(e) => set("estado", e.target.value)}><option value="">Todos</option>{["done", "exception", "failed", "held", "waiting"].map((s) => <option key={s} value={s}>{STATE[s]}</option>)}</select></label>
        {rule && <Button kind="quiet" onClick={() => set("regla", "")}>Ver todas las reglas</Button>}
      </div>
      <Problem error={submit.error} />
      <Loaded query={logs} what="el historial">{(d) => d.results.length ? <>
        <Table caption="Historial de automatizaciones" rows={d.results} id={(l) => String(l.id)} columns={[
          { key: "l", label: "Registro", render: (l) => l.route ? <Link to={l.route} state={{ from: { to: "/automatizaciones?ver=historial", label: "Automatizaciones" } }}>{l.label}</Link> : l.label },
          { key: "r", label: "Regla", render: (l) => <>{l.rule}<br /><span className="small">{l.event}</span></> },
          { key: "s", label: "Resultado", render: (l) => <><Status value={l.state} label={STATE[l.state] ?? l.state} /><br /><span className="small">{l.result}</span></> },
          { key: "f", label: "Cuándo", render: (l) => moment(l.at) },
        ]} action={(l) => l.needs_approval && can("task.resolve") ? <Button onClick={() => act(l, "approve")}>Aprobar</Button> : ["failed", "held", "exception"].includes(l.state) && can("rule.write") ? <Button onClick={() => act(l, "retry")}>Reintentar</Button> : null} />
        <Pager page={d} go={(n) => set("page", String(n))} noun="historial" />
      </> : <Empty title="Las reglas todavía no han actuado." />}</Loaded>
    </>
  );
}
