import { useState } from "react";
import { Link } from "react-router";
import { routeOf, useApp, useData, useSubmit } from "../app";
import { day } from "../format";
import { Button, Facts, Money, PageHead, Problem, Section, Table } from "../ui/base";

interface Answer { question: string; mode: string; date: string; text: string; total?: string; filters?: string; route?: string; rows?: { label: string; resource: string; id: string; amount: string | null }[] }
const IDEAS = ["¿Cuánto nos deben?", "¿Qué debo pagar esta semana?", "¿Cuánto dinero hay?", "¿Por qué bajó el margen?"];

export function Assistant() {
  const { api } = useApp();
  const [q, setQ] = useState("");
  const [answers, setAnswers] = useState<Answer[]>([]);
  const submit = useSubmit();
  const metrics = useData<{ accuracy: string | null; [k: string]: unknown }>("assistant/metrics");
  const ask = (question: string) => void submit.run([question, answers.length], (key) => api.act<Answer>("assistant", { question }, { key })).then((r) => { if (r) { setAnswers([r, ...answers]); setQ(""); } });
  return (
    <>
      <PageHead title="Preguntar por tus cifras" lead="Las respuestas salen de tus registros y de lo que tu perfil puede ver. No inventa valores ni aprueba nada." back={[{ to: "/mas", label: "Más" }]} />
      <form className="ask" onSubmit={(e) => { e.preventDefault(); if (q.trim()) ask(q.trim()); }}>
        <label className="inline-field grow"><span>Tu pregunta</span><input value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <button className="btn primary" disabled={submit.busy || !q.trim()}>{submit.busy ? "Calculando…" : "Preguntar"}</button>
      </form>
      <div className="actions">{IDEAS.map((i) => <Button key={i} kind="quiet" onClick={() => ask(i)}>{i}</Button>)}</div>
      <Problem error={submit.error} />
      <div aria-live="polite">{answers.map((a, n) => (
        <Section key={answers.length - n} title={a.question}>
          <p className="answer">{a.text}</p>
          <Facts items={[["Fecha de los datos", day(a.date)], ...(a.filters ? [["Qué se incluyó", a.filters] as [string, string]] : []), ["Cómo se calculó", a.mode]]} />
          {a.rows && a.rows.length > 0 && <Table caption="Registros usados" rows={a.rows} id={(r, i) => r.id + i} columns={[
            { key: "l", label: "Registro", render: (r) => r.resource ? <Link to={routeOf(r.resource, r.id)} state={{ from: { to: "/preguntar", label: "Tu pregunta" } }}>{r.label}</Link> : r.label }, { key: "a", label: "Valor", money: true, render: (r) => <Money value={r.amount} /> },
          ]} foot={a.total ? ["Total", <Money key="t" value={a.total} strong />] : undefined} />}
          {a.route && <Link to={a.route}>Ver el informe completo</Link>}
        </Section>
      ))}</div>
      <p className="small">{metrics.data?.accuracy ? `En tus documentos revisados, la lectura automática acertó ${metrics.data.accuracy}.` : "Todavía no hay suficientes documentos revisados para medir qué tan bien lee."}</p>
    </>
  );
}
