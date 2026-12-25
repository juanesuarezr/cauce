import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useApp, useData, useSubmit } from "../app";
import { day, moment, plural } from "../format";
import { Button, Dialog, Empty, Facts, Icon, LinkButton, Loaded, Money, Notice, PageHead, Problem, Section, Status, Table, Tabs, announce } from "../ui/base";
import { RecordForm } from "../ui/form";
import { RecordList } from "../ui/records";
import { routeOf } from "../app";
import type { TodayData } from "./today";

interface Finding { resource: string; id: string; label: string; detail: string; amount: string | null }
interface Task {
  id: string; code: string; title: string; state: string; state_label: string; period: string; due_date: string | null; why: string; found: string; count: number;
  impact: string | null; findings: Finding[]; evidence: string; role_label: string; route: string; area: string; kind: string; decision: string; decided_by: string;
  decided_at: string | null; last_checked: string; version: number; next: string; can_resolve: boolean;
}

export function Inbox() {
  const [params, setParams] = useSearchParams();
  const { can, meta } = useApp();
  const tab = params.get("ver") ?? "hoy";
  const today = useData<TodayData>("today");
  const tasks = useData<{ count: number; results: Task[]; to_confirm: number }>("tasks");
  const tabs = [
    { key: "hoy", label: "Por atender", count: today.data?.count },
    ...(meta.resources["documents"] ? [{ key: "documentos", label: "Documentos" }] : []),
    { key: "tareas", label: "Tareas del periodo", count: tasks.data?.count },
    ...(can("tax.verify") || can("tax.read") ? [{ key: "confirmar", label: "Por confirmar", count: tasks.data?.to_confirm }] : []),
  ];
  return (
    <>
      <PageHead title="Pendientes" lead="Todo lo que espera una decisión tuya, con lo más urgente arriba." />
      {can("document.import") && <Upload />}
      <Tabs tabs={tabs} value={tab} onChange={(k) => setParams(k === "hoy" ? {} : { ver: k }, { replace: true })} />
      {tab === "hoy" && (
        <Loaded query={today}>{(t) => t.items.length ? (
          <Table caption="Por atender" rows={t.items} id={(i) => i.route + i.title} action={(i) => <LinkButton to={i.route} state={{ from: { to: "/pendientes", label: "Pendientes" } }}>{i.action}<span className="sr-only">: {i.title}</span></LinkButton>} columns={[
            { key: "t", label: "Pendiente", render: (i) => <><strong>{i.title}</strong><br /><span className="small">{i.detail}</span></> },
            { key: "d", label: "Fecha", brief: true, render: (i) => day(i.due_date) },
            { key: "a", label: "Valor", money: true, render: (i) => <Money value={i.amount} /> },
          ]} />
        ) : <Empty title="No hay nada por atender ahora."><LinkButton to="/pendientes?ver=tareas">Ver las tareas del periodo</LinkButton></Empty>}</Loaded>
      )}
      {tab === "documentos" && <RecordList resource="documents" />}
      {tab === "tareas" && <Tasks />}
      {tab === "confirmar" && <ToConfirm />}
    </>
  );
}

/** The public trial takes requests of 4 MB at most; phone photos are often larger. An installed Cauce keeps the original. */
async function lighter(file: File): Promise<File> {
  if (!file.type.startsWith("image/") || file.size < 3_500_000) return file;
  const image = await createImageBitmap(file).catch(() => null);
  if (!image) return file;
  const scale = Math.min(1, 2200 / Math.max(image.width, image.height));
  const canvas = Object.assign(document.createElement("canvas"), { width: image.width * scale, height: image.height * scale });
  canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/jpeg", 0.85));
  return blob ? new File([blob], file.name.replace(/\.\w+$/, ".jpg"), { type: "image/jpeg", lastModified: file.lastModified }) : file;
}

interface Uploaded { id: string; created: boolean; status: string; label: string; file: string; message: string; bill: { id: string } | null }
function Upload() {
  const { api, meta, session } = useApp();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const submit = useSubmit();
  const [over, setOver] = useState(false);
  const [done, setDone] = useState<Uploaded[]>([]);
  const samples = useData<{ results: { key: string; name: string; explain: string }[] }>(meta.org.mode === "practice" ? "practice/files" : null);
  async function add(files: File[]) {
    if (!files.length) return;
    if (session.demo) files = await Promise.all(files.map(lighter));
    const form = new FormData();
    files.forEach((f) => form.append("file", f));
    const r = await submit.run(files.map((f) => f.name + f.size + f.lastModified), () => api.upload<{ results: Uploaded[] }>("documents/import", form));
    if (!r) return;
    const only = r.results.length === 1 ? r.results[0]! : null;
    if (only?.created) { announce("Archivo recibido. Revisa los datos."); void navigate(`/documentos/${only.id}`); }
    else setDone(r.results);
  }
  async function sample(key: string, name: string) {
    const blob = await fetch(`${api.base}practice/files/${key}`).then((r) => r.blob());
    await add([new File([blob], name, { type: blob.type, lastModified: 0 })]);
  }
  const open = params.get("subir") === "1";
  return (
    <section className={`drop${over ? " over" : ""}`} aria-labelledby="subir" data-help="subir-factura"
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); void add([...e.dataTransfer.files]); }}>
      <div>
        <h2 id="subir">Registrar un gasto</h2>
        <p>Sube la factura que recibiste. Te ayudaremos a revisar los datos antes de guardarla.</p>
        <p className="small">Sirve el XML, el PDF, un ZIP o una foto. <span className="wide-text">También puedes arrastrarla hasta aquí.</span></p>
      </div>
      <div className="actions">
      <label className="btn primary file-btn phone-text"><Icon name="camara" />Tomar foto
        <input type="file" className="sr-only" accept="image/jpeg,image/png" capture="environment" disabled={submit.busy} onChange={(e) => { void add([...(e.target.files ?? [])]); e.target.value = ""; }} /></label>
      <label className={`btn ${open ? "primary" : "plain"} file-btn`}>{submit.busy ? "Leyendo el archivo…" : "Elegir archivo"}
        <input type="file" multiple className="sr-only" accept=".xml,.pdf,.zip,.png,.jpg,.jpeg" disabled={submit.busy} onChange={(e) => { void add([...(e.target.files ?? [])]); e.target.value = ""; }} /></label>
      </div>
      <Problem error={submit.error} />
      {done.length > 0 && (
        <ul className="uploaded" role="status">{done.map((d, i) => (
          <li key={i}><strong>{d.file}</strong>: {d.message || "Recibida."} <Link to={d.bill ? `/dinero/gastos/${d.bill.id}` : `/documentos/${d.id}`}>{d.created ? "Revisar" : "Comparar facturas"}</Link></li>
        ))}</ul>
      )}
      {samples.data && (
        <details open={open}><summary>Usar un archivo de práctica</summary>
          <ul className="files">{samples.data.results.filter((s) => /factura|scan|foto/i.test(s.key + s.name)).map((s) => <li key={s.key}><Button onClick={() => void sample(s.key, s.name)} disabled={submit.busy}>{s.explain}</Button> <a className="small" href={`${api.base}practice/files/${s.key}`} download={s.name}>Descargar {s.name}</a></li>)}</ul>
        </details>
      )}
      {open && <Button kind="quiet" onClick={() => setParams({}, { replace: true })}>Ahora no</Button>}
    </section>
  );
}

const STATES: [string, string][] = [["", "Abiertas"], ["review", "Por revisar"], ["waiting", "En espera"], ["blocked", "Bloqueadas"], ["resolved", "Resueltas"]];
function Tasks() {
  const [params, setParams] = useSearchParams();
  const { refresh, api } = useApp();
  const submit = useSubmit();
  const state = params.get("estado") ?? "", q = params.get("q") ?? "";
  const list = useData<{ count: number; results: Task[]; updated_at: string }>(`tasks?${new URLSearchParams({ ...(state && { state }), ...(q && { q }) })}`);
  const set = (k: string, v: string) => { const n = new URLSearchParams(params); v ? n.set(k, v) : n.delete(k); setParams(n, { replace: true }); };
  return (
    <Section title="Tareas del periodo" note="Cauce revisa tus datos y te dice qué encontró en cada control. Tú decides cuándo está resuelto."
      action={<Button busy={submit.busy} onClick={() => void submit.run("refresh", (key) => api.act("tasks/refresh", {}, { key })).then(() => { void refresh(); announce("Revisamos tus datos de nuevo."); })}>Revisar ahora</Button>}>
      <div className="filters">
        <label className="inline-field"><span>Estado</span><select value={state} onChange={(e) => set("estado", e.target.value)}>{STATES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="inline-field"><span>Buscar en las tareas</span><input type="search" defaultValue={q} onKeyDown={(e) => { if (e.key === "Enter") set("q", e.currentTarget.value); }} onBlur={(e) => set("q", e.target.value)} /></label>
      </div>
      <Loaded query={list} what="las tareas">{(d) => d.results.length ? (
        <Table caption="Tareas" rows={d.results} id={(t) => t.id} columns={[
          { key: "t", label: "Tarea", render: (t) => <><Link to={`/pendientes/${t.id}`}>{t.title}</Link><br /><span className="small">{t.found}</span></> },
          { key: "s", label: "Estado", brief: true, render: (t) => <Status value={t.state} label={t.state_label} /> },
          { key: "d", label: "Para", brief: true, render: (t) => day(t.due_date) },
          { key: "r", label: "Responsable", render: (t) => t.role_label },
          { key: "i", label: "Valor", money: true, render: (t) => <Money value={t.impact} /> },
        ]} />
      ) : <Empty title="No hay tareas con estos filtros." />}</Loaded>
    </Section>
  );
}

export function TaskPage({ id }: { id: string }) {
  const task = useData<Task>(`tasks/${id}`);
  const { api } = useApp();
  const [closing, setClosing] = useState(false);
  const submit = useSubmit();
  return (
    <Loaded query={task} what="la tarea">{(t) => (
      <>
        <PageHead title={t.title} lead={t.found} back={[{ to: "/pendientes?ver=tareas", label: "Tareas" }]}>
          {t.can_resolve && t.state !== "resolved" && <Button kind={t.count ? "plain" : "primary"} onClick={() => setClosing(true)}>Marcar como resuelta</Button>}
          <LinkButton kind={t.count ? "primary" : "plain"} to={t.route}>Ir a trabajarla</LinkButton>
        </PageHead>
        <Problem error={submit.error} />
        <Section title="Por qué importa"><p>{t.why}</p></Section>
        <Section title={t.count ? plural(t.count, "caso por revisar", "casos por revisar") : "Qué revisamos"} note={t.next}>
          {t.findings.length > 0 && <Table caption="Casos" rows={t.findings} id={(f, i) => f.id + i} columns={[
            { key: "l", label: "Registro", render: (f) => f.resource && f.id ? <Link to={routeOf(f.resource, f.id)} state={{ from: { to: `/pendientes/${id}`, label: t.title } }}>{f.label}</Link> : f.label },
            { key: "d", label: "Qué encontramos", render: (f) => f.detail },
            { key: "a", label: "Valor", money: true, render: (f) => <Money value={f.amount} /> },
          ]} />}
        </Section>
        <Section title="Datos de la tarea"><Facts items={[
          ["Estado", <Status value={t.state} label={t.state_label} />], ["Periodo", t.period], ["Fecha", day(t.due_date)], ["Responsable", t.role_label],
          ["Soporte que la demuestra", t.evidence], ["Tipo", t.kind], ["Última revisión", moment(t.last_checked)], ...(t.decision ? [["Conclusión", `${t.decision} (${t.decided_by}, ${moment(t.decided_at)})`] as [string, string]] : []),
        ]} /></Section>
        {t.can_resolve && t.state !== "resolved" && (
          <div className="actions">{([["progress", "Estoy en ella"], ["waiting", "Espero una respuesta"], ["blocked", "Está bloqueada"]] as const).filter(([s]) => s !== t.state).map(([s, l]) => <Button key={s} onClick={() => void submit.run([s, t.version], (key) => api.act(`tasks/${id}/resolve`, { version: t.version, state: s, decision: "" }, { key }))}>{l}</Button>)}</div>
        )}
        {closing && (
          <Dialog title="Marcar como resuelta" onClose={() => setClosing(false)}>
            {t.count > 0 && <Notice tone="warn">{plural(t.count, "caso sigue abierto", "casos siguen abiertos")}. Si los aceptas así, escribe por qué.</Notice>}
            <RecordForm submit="Marcar como resuelta" onCancel={() => setClosing(false)} fields={[
              { key: "decision", label: "Tu conclusión", type: "longtext", required: true, editable: true, help: "Queda en el historial con tu nombre." },
              ...(t.count ? [{ key: "accept_findings", label: "Revisé los casos abiertos y los acepto", type: "boolean" as const, required: true, editable: true, help: "" }] : []),
            ]} onSubmit={async (v, key) => { await api.act(`tasks/${id}/resolve`, { ...v, version: t.version, state: "resolved" }, { key }); await task.refetch(); announce("Tarea resuelta."); setClosing(false); }} />
          </Dialog>
        )}
      </>
    )}</Loaded>
  );
}

function ToConfirm() {
  const { can, api, refresh } = useApp();
  const list = useData<{ results: { gate: string; route: string; tasks: { id: string; title: string; kind: string }[] }[] }>("tasks/to-confirm");
  const [saying, setSaying] = useState<{ id: string; title: string } | null>(null);
  return (
    <Section title="Tareas por confirmar" note="No sabemos si estas tareas aplican a tu empresa. Al completar tus datos se activan o desaparecen.">
      <Loaded query={list}>{(d) => d.results.length ? d.results.map((g) => (
        <div key={g.gate} className="deep">
          <LinkButton to={g.route}>Completar estos datos</LinkButton>
          <ul className="plain-list">{g.tasks.map((t) => <li key={t.id}><span>{t.title} <span className="small">{t.kind}</span></span>{can("tax.verify") && <Button kind="quiet" onClick={() => setSaying(t)}>No aplica</Button>}</li>)}</ul>
        </div>
      )) : <Empty title="Ya confirmaste todo lo que aplica." />}</Loaded>
      {saying && <Dialog title={`No aplica: ${saying.title}`} onClose={() => setSaying(null)}><RecordForm submit="Decidir que no aplica" onCancel={() => setSaying(null)} fields={[{ key: "reason", label: "Motivo", type: "longtext", required: true, editable: true, help: "Escribe la norma o el dato que lo sustenta." }]}
        onSubmit={async (v, key) => { await api.act("tasks/not-applicable", { code: saying.id, ...v }, { key }); await refresh(); setSaying(null); }} /></Dialog>}
    </Section>
  );
}
