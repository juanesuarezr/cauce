import { useEffect, useRef, useState } from "react";
import { Link, matchPath, useLocation } from "react-router";
import { useApp } from "../app";
import { Button } from "../ui/base";

export interface Guide {
  id: string; version: number; reviewed: string; routes: string[]; roles: string[]; title: string; purpose: string; needs: string[];
  steps: { text: string; target?: string }[]; example: string; after: string; missing: string; who: string; synonyms: string[];
}
interface Term { term: string; meaning: string; example: string; synonyms: string[] }

const files = import.meta.glob<{ default: Guide | { terms: Term[] } }>("../../../../content/help/es-CO/*.json", { eager: true });
const all = Object.values(files).map((f) => f.default);
export const GUIDES = all.filter((x): x is Guide => "routes" in x);
export const TERMS = all.flatMap((x) => ("terms" in x ? x.terms : []));

const plain = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
/** Words match titles first, then synonyms, then the text. Works without internet. */
export function searchHelp(q: string): { guides: Guide[]; terms: Term[] } {
  const words = plain(q).split(/\s+/).filter((w) => w.length > 1);
  if (!words.length) return { guides: [], terms: [] };
  const score = (parts: string[]) => parts.reduce((n, p, i) => n + words.filter((w) => plain(p).includes(w)).length * (parts.length - i), 0);
  const rank = <T,>(list: T[], parts: (x: T) => string[]) => list.map((x) => [score(parts(x)), x] as const).filter(([n]) => n > 0).sort((a, b) => b[0] - a[0]).map(([, x]) => x);
  return { guides: rank(GUIDES, (g) => [g.title, g.synonyms.join(" "), g.purpose]), terms: rank(TERMS, (t) => [t.term, t.synonyms.join(" "), t.meaning]) };
}
export function guideFor(path: string, roles: string[]): Guide {
  const fits = GUIDES.filter((g) => g.routes.some((r) => r !== "*" && matchPath(r, path)));
  return fits.find((g) => g.roles.some((r) => roles.includes(r))) ?? fits.find((g) => !g.roles.length) ?? fits[0] ?? GUIDES.find((g) => g.routes.includes("*"))!;
}

export function HelpPanel({ onClose }: { onClose: () => void }) {
  const { meta } = useApp();
  const { pathname } = useLocation();
  const [guide, setGuide] = useState<Guide>(() => guideFor(pathname, meta.me.roles));
  const [q, setQ] = useState("");
  const [step, setStep] = useState(0);
  const [touring, setTouring] = useState(false);
  const head = useRef<HTMLHeadingElement>(null);
  useEffect(() => { setGuide(guideFor(pathname, meta.me.roles)); setStep(0); }, [pathname, meta.me.roles]);
  useEffect(() => head.current?.focus(), []);
  const found = searchHelp(q);
  if (touring) return <Tour guide={guide} step={step} setStep={setStep} onClose={() => setTouring(false)} />;
  return (
    <aside className="help" aria-label="Ayuda" onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="dialog-head"><h2 ref={head} tabIndex={-1}>{q ? "Buscar ayuda" : guide.title}</h2><Button kind="quiet" onClick={onClose}>Cerrar</Button></div>
      <label className="inline-field"><span>Buscar en la ayuda</span><input type="search" value={q} placeholder="Por ejemplo, pago incompleto" onChange={(e) => setQ(e.target.value)} /></label>
      {q ? (
        <div role="status">
          {found.guides.length + found.terms.length === 0 && <p>No encontramos esa palabra. Prueba con otra, como factura, banco o proyecto.</p>}
          <ul className="plain-list">{found.guides.slice(0, 5).map((g) => <li key={g.id}><button type="button" className="link" onClick={() => { setGuide(g); setQ(""); setStep(0); }}>{g.title}</button></li>)}</ul>
          {found.terms.slice(0, 4).map((t) => <div key={t.term} className="term"><strong>{t.term}</strong><p>{t.meaning}</p><p className="small">Ejemplo: {t.example}</p></div>)}
        </div>
      ) : (
        <>
          <h3>Para qué sirve</h3><p>{guide.purpose}</p>
          <h3>Qué necesitas</h3><ul>{guide.needs.map((n) => <li key={n}>{n}</li>)}</ul>
          <h3>Paso {step + 1} de {guide.steps.length}</h3>
          <p aria-live="polite">{guide.steps[step]!.text}</p>
          <div className="actions"><Button disabled={step === 0} onClick={() => setStep(step - 1)}>Anterior</Button><Button disabled={step === guide.steps.length - 1} onClick={() => setStep(step + 1)}>Siguiente</Button>
            <Button kind="primary" onClick={() => setTouring(true)}>Muéstrame en pantalla</Button></div>
          <h3>Ejemplo con números</h3><p>{guide.example}</p>
          <h3>Qué pasa al confirmar</h3><p>{guide.after}</p>
          <h3>Si te falta un dato</h3><p>{guide.missing}</p>
          <h3>Quién puede ayudarte</h3><p>{guide.who}</p>
          <p><Link to="/preguntar">Preguntar por tus cifras</Link></p>
        </>
      )}
    </aside>
  );
}

/** Points at the real control. It never presses anything for the person. */
function Tour({ guide, step, setStep, onClose }: { guide: Guide; step: number; setStep: (n: number) => void; onClose: () => void }) {
  const [box, setBox] = useState<DOMRect | null>(null);
  const card = useRef<HTMLDivElement>(null);
  const current = guide.steps[step]!;
  useEffect(() => {
    const el = current.target ? document.querySelector<HTMLElement>(`[data-help="${current.target}"]`) : null;
    el?.scrollIntoView({ block: "center" });
    const place = () => setBox(el?.isConnected ? el.getBoundingClientRect() : null);
    place();
    card.current?.focus();
    addEventListener("scroll", place, true);
    addEventListener("resize", place);
    return () => { removeEventListener("scroll", place, true); removeEventListener("resize", place); };
  }, [current.target, step]);
  return (
    <>
      {box && <div className="spot" aria-hidden="true" style={{ top: box.top - 6, left: box.left - 6, width: box.width + 12, height: box.height + 12 }} />}
      <div className="tour" ref={card} tabIndex={-1} role="dialog" aria-label={`${guide.title}, paso ${step + 1} de ${guide.steps.length}`} onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
        <p className="small">Paso {step + 1} de {guide.steps.length}</p>
        <p>{current.text}</p>
        {current.target && !box && <p className="small">Ese botón no está en esta pantalla. Puede faltar un paso anterior o un permiso.</p>}
        <div className="actions">
          <Button disabled={step === 0} onClick={() => setStep(step - 1)}>Anterior</Button>
          {step < guide.steps.length - 1 ? <Button kind="primary" onClick={() => setStep(step + 1)}>Siguiente</Button> : <Button kind="primary" onClick={() => { setStep(0); onClose(); }}>Terminar</Button>}
          <Button kind="quiet" onClick={onClose}>Cerrar guía</Button>
        </div>
      </div>
    </>
  );
}
