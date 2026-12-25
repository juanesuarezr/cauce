import { Link } from "react-router";
import { useApp, useData } from "../app";
import { day, money, plural } from "../format";
import { Empty, LinkButton, Loaded, Money, Notice, PageHead, Section, Table } from "../ui/base";

interface Item { title: string; detail: string; route: string; action: string; amount: string | null; due_date: string | null }
interface Week { start: string; balance: string; in: string; out: string }
export interface TodayData {
  items: Item[]; count: number; next: Item | null; date: string;
  cash?: { available: string; at: string; weeks: Week[] };
  receivable?: { amount: string; count: number };
  payable?: { amount: string; count: number };
  backup?: { at: string | null; same_disk: boolean | null };
  setup: { title: string; done: boolean; route: string }[];
}

export function Today() {
  const { session, meta, can } = useApp();
  const today = useData<TodayData>("today");
  const from = { state: { from: { to: "/hoy", label: "Hoy" } } };
  return (
    <>
      <PageHead title="Hoy" lead={`Hola, ${(session.visitor ? meta.me.name : session.user?.name ?? "").split(" ")[0]}. Empieza por lo primero de la lista.`} />
      <Loaded query={today} what="tu día">
        {(t) => (
          <div className="today">
            {t.next ? (
              <section className="next" aria-labelledby="siguiente" data-help="siguiente">
                <p className="small" id="siguiente">Lo siguiente</p>
                <h2>{t.next.title}</h2>
                <p>{t.next.detail} {t.next.amount && <Money value={t.next.amount} strong />}</p>
                <LinkButton kind="primary" to={t.next.route} {...from}>Empezar</LinkButton>
              </section>
            ) : <Empty title="No tienes nada urgente."><LinkButton to="/pendientes">Ver las tareas del periodo</LinkButton></Empty>}

            {t.setup.length > 0 && (
              <Section title="Deja lista tu empresa" note={`${t.setup.filter((s) => s.done).length} de ${t.setup.length} pasos listos. Puedes hacerlos en cualquier orden.`}>
                <ul className="steps">{t.setup.map((s) => <li key={s.title} className={s.done ? "done" : ""}>{s.done ? <span>{s.title}. Listo</span> : <Link to={s.route}>{s.title}</Link>}</li>)}</ul>
              </Section>
            )}

            {(t.cash || t.receivable || t.payable) && (
              <section className="block money" aria-label="Tu dinero">
                <div className="figures">
                  {t.cash && <Link to="/dinero/bancos" {...from}><span>Disponible en bancos y caja</span><strong className="num">{money(t.cash.available)}</strong><span className="small">Al {day(t.cash.at)}</span></Link>}
                  {t.receivable && <Link to="/informes/receivables?detalle=field%3Damount" {...from}><span>Te deben</span><strong className="num">{money(t.receivable.amount)}</strong><span className="small">{plural(t.receivable.count, "factura", "facturas")}</span></Link>}
                  {t.payable && <Link to="/informes/payables?detalle=field%3Damount" {...from}><span>Debes</span><strong className="num">{money(t.payable.amount)}</strong><span className="small">{plural(t.payable.count, "gasto aprobado", "gastos aprobados")}</span></Link>}
                </div>
                {t.cash && <CashChart weeks={t.cash.weeks} />}
              </section>
            )}

            {t.items.length > 1 && (
              <Section title="También te espera" action={<LinkButton kind="quiet" to="/pendientes">Ver todo</LinkButton>}>
                <Table caption="Pendientes de hoy" rows={t.items.slice(1, 9)} id={(i) => i.route + i.title} columns={[
                  { key: "t", label: "Pendiente", render: (i) => <><Link to={i.route} {...from}>{i.title}</Link><br /><span className="small">{i.detail}</span></> },
                  { key: "d", label: "Fecha", brief: true, render: (i) => day(i.due_date) },
                  { key: "a", label: "Valor", money: true, render: (i) => <Money value={i.amount} /> },
                ]} />
              </Section>
            )}

            {t.backup && !t.backup.at && can("backup.run") && <Notice tone="warn" action={<LinkButton to="/ajustes/copias">Hacer una copia</LinkButton>}>Todavía no hay una copia de seguridad. Si este equipo falla, perderías tu información.</Notice>}
          </div>
        )}
      </Loaded>
    </>
  );
}

/** One line: will there be money each week? The same numbers are in the table below it. */
function CashChart({ weeks }: { weeks: Week[] }) {
  const values = weeks.map((w) => Number(w.balance));
  const top = Math.max(...values, 0), low = Math.min(...values, 0), span = top - low || 1;
  const W = 100, H = 128, x = (i: number) => (i * W) / Math.max(1, weeks.length - 1), y = (v: number) => 10 + ((top - v) / span) * (H - 20);
  const worst = values.indexOf(Math.min(...values));
  // Level at every week, so the curve never shows money that the figures do not have.
  const flow = values.map((v, i) => { if (!i) return `M0,${y(v)}`; const m = (x(i - 1) + x(i)) / 2; return `C${m},${y(values[i - 1]!)} ${m},${y(v)} ${x(i)},${y(v)}`; }).join("");
  const short = values.some((v) => v < 0);
  return (
    <figure className="chart">
      <figcaption>{short ? <strong>Faltaría dinero la semana del {day(weeks[values.findIndex((v) => v < 0)]!.start)}.</strong> : <>El dinero alcanza las próximas {weeks.length} semanas. El punto más bajo sería <strong>{money(weeks[worst]!.balance)}</strong> en la semana del {day(weeks[worst]!.start)}.</>}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="cauce" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopOpacity="0.28" /><stop offset="1" stopOpacity="0.02" /></linearGradient></defs>
        <path d={`${flow}L${W},${y(0)}L0,${y(0)}Z`} className="area" />
        <line x1="0" x2={W} y1={y(0)} y2={y(0)} className="axis" />
        <path d={flow} className="line" />
        {["halo", "punto"].map((k) => <path key={k} d={`M${x(worst)},${y(values[worst]!)}h0.001`} className="dot" />)}
      </svg>
      <p className="ends small" aria-hidden="true"><span>{day(weeks[0]!.start)}</span><span>{day(weeks.at(-1)!.start)}</span></p>
      <details><summary>Ver las cifras por semana</summary>
        <Table caption="Caja prevista por semana" rows={weeks} id={(w) => w.start} main="b" columns={[
          { key: "w", label: "Semana del", render: (w) => day(w.start) },
          { key: "i", label: "Entraría", money: true, render: (w) => <Money value={w.in} /> },
          { key: "o", label: "Saldría", money: true, render: (w) => <Money value={w.out} /> },
          { key: "b", label: "Quedaría", money: true, render: (w) => <Money value={w.balance} /> },
        ]} />
      </details>
    </figure>
  );
}
