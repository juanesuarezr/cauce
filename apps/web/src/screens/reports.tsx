import { useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import { routeOf, useApp, useData } from "../app";
import { day, decimal, isZero, percent, plural } from "../format";
import { Dialog, Empty, Loaded, Money, Notice, PageHead, Table, type Column } from "../ui/base";
import { RefPicker } from "../ui/form";

type Cell = string | number | boolean | null | Record<string, string | null>;
interface ReportRow { label: string; level?: string; drill?: Record<string, string | null>; link?: { resource: string; id: string }; note?: string; [k: string]: Cell | undefined }
interface Report { key: string; title: string; explain: string; params: string[]; since: string | null; until: string; columns: { key: string; label: string; type: string; average?: boolean }[]; rows: ReportRow[]; total?: ReportRow; note?: string }
interface Drill { rows: { label: string; amount: string; date: string | null; resource: string; id: string; detail: string; entry: string | null }[]; count: number; total: string }

export function Reports() {
  const list = useData<{ results: { key: string; title: string; explain: string }[] }>("reports");
  return (
    <>
      <PageHead title="Informes" lead="Cada cifra se abre hasta el registro y el documento que la explican." />
      <Loaded query={list} what="los informes">{(d) => <ul className="directory">{d.results.map((r) => <li key={r.key}><Link to={`/informes/${r.key}`}>{r.title}</Link><p className="small">{r.explain}</p></li>)}</ul>}</Loaded>
    </>
  );
}

const PASS = ["since", "until", "account", "project", "delay"];
export function ReportPage({ name }: { name: string }) {
  const { api, can } = useApp();
  const [params, setParams] = useSearchParams();
  const here = useLocation();
  const from = (here.state as { from?: { to: string; label: string } } | null)?.from;
  const list = useData<{ results: { key: string; title: string; explain: string; params: string[] }[] }>("reports");
  const info = list.data?.results.find((r) => r.key === name);
  const query = new URLSearchParams(PASS.filter((k) => params.get(k)).map((k) => [k, params.get(k)!])).toString();
  const waits = info?.params.includes("account") && !params.get("account");
  const report = useData<Report>(info && !waits ? `reports/${name}?${query}` : null);
  const set = (changes: Record<string, string>, replace = true) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) v ? next.set(k, v) : next.delete(k);
    setParams(next, { replace, state: here.state });
  };
  const [account, setAccount] = useState(params.get("account") ?? "");
  const drill = params.get("detalle");
  if (list.data && !info) return <><PageHead title="Informe" back={[{ to: "/informes", label: "Informes" }]} /><Notice tone="warn" title="Tu perfil no puede ver este informe">Pide el permiso a quien administra las personas de tu empresa.</Notice></>;
  return (
    <>
      <PageHead title={info?.title ?? "Informe"} lead={info?.explain} back={[from ? { ...from, history: true } : { to: "/informes", label: "Informes" }]}>
        {can("report.export") && !waits && (["csv", "xlsx", "pdf"] as const).map((f) => <a key={f} className="btn plain" download href={`${api.base}reports/${name}?${query}&format=${f}`}>{f === "xlsx" ? "Excel" : f.toUpperCase()}</a>)}
      </PageHead>
      <div className="filters">
        {info?.params.includes("since") && <label className="inline-field"><span>Desde</span><input type="date" value={params.get("since") ?? report.data?.since ?? ""} onChange={(e) => set({ since: e.target.value, detalle: "" })} /></label>}
        {info?.params.includes("until") && <label className="inline-field"><span>Hasta</span><input type="date" value={params.get("until") ?? report.data?.until ?? ""} onChange={(e) => set({ until: e.target.value, detalle: "" })} /></label>}
        {info?.params.includes("account") && <div className="inline-field"><label htmlFor="cuenta">Cuenta</label><RefPicker resource="accounts" value={account} onChange={(v) => { setAccount(v); set({ account: v }); }} aria={{ id: "cuenta" }} /></div>}
        {info?.params.includes("delay") && <label className="inline-field"><span>Si los clientes pagan</span><select value={params.get("delay") ?? "0"} onChange={(e) => set({ delay: e.target.value === "0" ? "" : e.target.value })}><option value="0">a tiempo</option><option value="15">15 días tarde</option><option value="30">30 días tarde</option><option value="60">60 días tarde</option></select></label>}
      </div>
      {waits ? <Empty title="Elige una cuenta para ver sus movimientos." /> : (
        <Loaded query={report} what="el informe">{(r) => (
          <>
            {r.note && <Notice>{r.note}</Notice>}
            {r.rows.length ? <Body report={r} open={(q) => set({ detalle: q }, false)} /> : <Empty title="No hay movimientos en estas fechas." />}
            <p className="small">{r.since && `Desde el ${day(r.since)} `}{r.since ? "hasta" : "Al"} {day(r.until)}. Valores en pesos colombianos.</p>
          </>
        )}</Loaded>
      )}
      {drill !== null && drill !== "" && info && <Detail report={name} title={info.title} query={drill} onClose={() => set({ detalle: "" })} />}
    </>
  );
}

function Body({ report, open }: { report: Report; open: (query: string) => void }) {
  const cell = (c: Report["columns"][number], row: ReportRow, total = false) => {
    const v = row[c.key];
    if (v === null || v === undefined || v === "") return "";
    if (c.type === "money") {
      const drill = row.drill ?? (total && ["receivables", "payables"].includes(report.key) ? {} : null);
      if (!drill || c.average || isZero(v as string)) return <Money value={v as string} strong={total} />;
      const q = new URLSearchParams({ until: report.until, ...(report.since ? { since: report.since } : {}), field: c.key, bucket: c.key });
      for (const [k, x] of Object.entries(drill)) if (x) q.set(k, x);
      return <button type="button" className="cell" aria-label={`${row.label}, ${c.label}: ver de dónde sale`} onClick={() => open(q.toString())}><Money value={v as string} strong={total || row.level === "subtotal"} /></button>;
    }
    if (c.type === "percent") return percent(v as string);
    if (c.type === "number") return decimal(v as string);
    if (c.type === "date") return day(v as string);
    const text = String(v);
    return row.link && c.key === "label" ? <Link to={routeOf(row.link.resource, row.link.id)} state={{ from: { to: location.pathname + location.search, label: report.title } }}>{text}</Link> : row.level === "subtotal" ? <strong>{text}</strong> : text;
  };
  const columns: Column<ReportRow>[] = report.columns.map((c) => ({ key: c.key, label: c.label, money: ["money", "percent", "number"].includes(c.type), render: (r) => cell(c, r) }));
  return <Table caption={report.title} rows={report.rows} id={(_, i) => String(i)} columns={columns} main="amount" foot={report.total && report.columns.map((c) => c.key === "label" ? report.total!.label : cell(c, report.total!, true))} />;
}

/** The exact list behind a figure; its total is the figure. */
function Detail({ report, title, query, onClose }: { report: string; title: string; query: string; onClose: () => void }) {
  const d = useData<Drill>(`reports/${report}/drilldown?${query}`);
  const here = useLocation();
  const from = { from: { to: here.pathname + here.search, label: title } };
  return (
    <Dialog title="De dónde sale este valor" wide onClose={onClose}>
      <Loaded query={d} what="la lista">{(x) => (
        <>
          <p>{plural(x.count, "registro suma", "registros suman")} <Money value={x.total} strong />.</p>
          <Table caption="Registros que explican el valor" rows={x.rows} id={(_, i) => String(i)} columns={[
            { key: "l", label: "Registro", render: (r) => <>{r.resource ? <Link to={routeOf(r.resource, r.id)} state={from}>{r.label}</Link> : r.label}{r.detail && <><br /><span className="small">{r.detail}</span></>}</> },
            { key: "d", label: "Fecha", render: (r) => day(r.date) },
            { key: "e", label: "Asiento", render: (r) => r.entry ? <Link to={`/r/entries/${r.entry}`} state={from}>Ver asiento</Link> : "" },
            { key: "a", label: "Valor", money: true, render: (r) => <Money value={r.amount} /> },
          ]} foot={["Total", "", "", <Money key="t" value={x.total} strong />]} />
        </>
      )}</Loaded>
    </Dialog>
  );
}
