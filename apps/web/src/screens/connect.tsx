import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, send } from "../api";
import { day, moment } from "../format";
import type { Session } from "../types";
import { Button, Loaded, PageHead, Problem, Section, announce } from "../ui/base";
import { Frame } from "./access";

export const AUTHORIZE = "/oauth/authorize";

/** An assistant sent the person here. Nothing is connected until they say yes. */
export function Authorize({ session, first }: { session: Session; first: string }) {
  const asked = useQuery<{ name: string }, ApiError>({ queryKey: ["connection-request"], queryFn: () => send("GET", `connections/request${location.search}`), retry: false });
  const companies = session.companies ?? [];
  const [org, setOrg] = useState(first);
  const practice = companies.find((c) => c.id === org)?.mode === "practice";
  const [choice, setWrite] = useState<boolean | null>(null);
  const write = choice ?? practice; // with real data, changing things is something the person turns on
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  if (asked.error) return <Frame title="No pudimos abrir esta conexión"><Problem error={asked.error} /></Frame>;
  if (!asked.data) return <main className="gate"><p role="status">Revisando la solicitud</p></main>;
  const { name } = asked.data;
  const allow = async () => {
    setBusy(true); setError(null);
    try {
      const { redirect } = await send<{ redirect: string }>("POST", "connections", { ...Object.fromEntries(new URLSearchParams(location.search)), org, write });
      location.assign(redirect);
    } catch (e) { setError(e as ApiError); setBusy(false); }
  };
  return (
    <Frame title={`Conectar ${name} con Cauce`} lead={`${name} podrá consultar en tu nombre lo mismo que tú puedes ver.`}>
      {companies.length > 1 ? (
        <div className="field"><label htmlFor="empresa">Empresa</label><select id="empresa" value={org} onChange={(e) => { setOrg(e.target.value); setWrite(null); }}>{companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
      ) : <p>Empresa: <strong>{companies[0]?.name}</strong>{practice && ", con datos ficticios"}.</p>}
      <label className="option"><input type="checkbox" checked={write} onChange={(e) => setWrite(e.target.checked)} />Permitir también crear, cambiar y aprobar registros</label>
      <p className="small">Lo que {name} consulte sale de Cauce y lo recibe el proveedor de ese asistente. No podrá cambiar permisos ni ver contraseñas. Puedes desconectarlo cuando quieras en Más › ChatGPT y Claude.</p>
      <Problem error={error} />
      <div className="form-foot"><Button kind="primary" busy={busy} onClick={() => void allow()}>Conectar</Button><Button kind="quiet" onClick={() => location.assign("/hoy")}>Cancelar</Button></div>
    </Frame>
  );
}

interface Linked { id: string; name: string; company: string; write: boolean; created_at: string; used_at: string | null }

export function Connections() {
  const client = useQueryClient();
  const linked = useQuery<{ url: string; results: Linked[] }, ApiError>({ queryKey: ["connections"], queryFn: () => send("GET", "connections") });
  const [error, setError] = useState<ApiError | null>(null);
  const copy = (url: string) => void navigator.clipboard.writeText(url).then(() => announce("Dirección copiada."));
  const end = (c: Linked) => void send("DELETE", `connections/${c.id}`).then(() => { announce(`${c.name} quedó desconectado.`); return client.invalidateQueries({ queryKey: ["connections"] }); }, setError);
  return (
    <>
      <PageHead title="ChatGPT y Claude" lead="Pregunta, registra y aprueba desde una conversación. Se aplican tus mismos permisos." back={[{ to: "/mas", label: "Más" }]} />
      <Loaded query={linked}>{(d) => <>
        <Section title="Conectar">
          <p className="code address">{d.url}</p>
          <div className="actions"><Button kind="primary" onClick={() => copy(d.url)}>Copiar dirección</Button></div>
          <h3>En Claude</h3>
          <ol className="steps-list"><li>Abre Configuración › Conectores y elige agregar un conector personalizado.</li><li>Escribe Cauce como nombre y pega la dirección.</li><li>Pulsa Conectar y autoriza en la pantalla de Cauce.</li></ol>
          <h3>En ChatGPT</h3>
          <ol className="steps-list"><li>En la configuración de Apps y conectores, activa el modo de desarrollador en las opciones avanzadas.</li><li>Crea una app con el nombre Cauce, pega la dirección y elige OAuth.</li><li>Autoriza en la pantalla de Cauce y activa la app en un chat nuevo.</li></ol>
          <p className="small">Los nombres de los menús y la disponibilidad dependen de tu plan. Para empezar, escribe: «¿Qué tengo pendiente hoy en Cauce?».</p>
        </Section>
        <Section title="Conectados">
          <Problem error={error} />
          {d.results.length ? <ul className="plain-list">{d.results.map((c) => <li key={c.id}><span><strong>{c.name}</strong> en {c.company}. {c.write ? "Consulta y registra." : "Solo consulta."} <span className="small">Desde el {day(c.created_at)}. {c.used_at ? `Último uso: ${moment(c.used_at)}.` : "Sin usar."}</span></span><Button onClick={() => end(c)}>Desconectar</Button></li>)}</ul> : <p>Todavía no hay ninguno.</p>}
        </Section>
      </>}</Loaded>
    </>
  );
}
