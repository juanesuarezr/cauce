import { useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Link, useNavigate, type LinkProps } from "react-router";
import { ApiError } from "../api";
import { useApp } from "../app";
import { money } from "../format";

const PATHS = {
  hoy: "M4 10.6 12 4l8 6.600V18a2 2 0 0 1-2 2h-3.500v-5.500h-5V20H6a2 2 0 0 1-2-2z", pendientes: "M4 13.500 6.300 6.400A2 2 0 0 1 8.200 5h7.600a2 2 0 0 1 1.900 1.400L20 13.500V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 13.500h4.500a3.500 3.500 0 0 0 7 0H20",
  trabajo: "M6 7.500h12a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V9.500a2 2 0 0 1 2-2zM9 7.500V6a1.500 1.500 0 0 1 1.500-1.500h3A1.500 1.500 0 0 1 15 6v1.500M4 12.500h16",
  dinero: "M17.500 7.500V6A1.500 1.500 0 0 0 16 4.500H6a2 2 0 0 0 0 4h12a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6.500M16 13.700h.01", informes: "M5.500 19.500v-7M12 19.500v-15M18.500 19.500v-10.500",
  mas: "M4.500 7h15M4.500 12h15M4.500 17h15", crear: "M12 5.500v13M5.500 12h13", buscar: "M10.800 4.500a6.300 6.300 0 1 0 0 12.600 6.300 6.300 0 0 0 0-12.600zM15.500 15.500l4.500 4.500",
  ayuda: "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17zM9.700 9.500a2.300 2.300 0 1 1 3.500 2c-.8.500-1.200 1-1.200 1.900M12 16.300h.01", atras: "M15 5l-7 7 7 7", filtrar: "M4.500 7.500h15M7.500 12h9M10.500 16.500h3",
  camara: "M6 7.500h1.800l1.400-2h5.600l1.400 2H18a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V9.500a2 2 0 0 1 2-2zM12 10a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
};
/** Always next to a name, visible or spoken; never the only explanation. */
export const Icon = ({ name }: { name: keyof typeof PATHS }) => <svg className="icon" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path d={PATHS[name]} /></svg>;

type Kind = "primary" | "plain" | "quiet" | "danger";

export function Button({ kind = "plain", busy, children, className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: Kind; busy?: boolean }) {
  return (
    <button type="button" className={`btn ${kind} ${className}`} aria-busy={busy || undefined} {...rest} disabled={rest.disabled || busy}>
      {busy ? "Guardando…" : children}
    </button>
  );
}

export const LinkButton = ({ kind = "plain", ...rest }: LinkProps & { kind?: Kind }) => <Link className={`btn ${kind}`} {...rest} />;

export function Money({ value, strong }: { value: string | null | undefined; strong?: boolean }) {
  const { meta } = useApp();
  return <span className={`num${strong ? " strong" : ""}${value?.startsWith("-") ? " negative" : ""}`}>{money(value, meta.org.currency)}</span>;
}

/** `history` returns to the exact place, with its filters, page and position. */
export interface Crumb { to: string; label: string; history?: boolean }
export function PageHead({ title, lead, back, children }: { title: string; lead?: ReactNode; back?: Crumb[]; children?: ReactNode }) {
  const navigate = useNavigate();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${title} · Cauce`;
    // After following a link, the reader continues from the new title instead of the old position.
    if (document.activeElement === document.body) heading.current?.focus({ preventScroll: true });
  }, [title]);
  return (
    <header className="page-head">
      {back && (
        <nav aria-label="Ruta" className="crumbs">
          <ol>{back.map((b) => <li key={b.to}><Link to={b.to} onClick={(e) => { if (b.history && !e.metaKey && !e.ctrlKey) { e.preventDefault(); void navigate(-1); } }}>{b.label}</Link></li>)}<li aria-current="page">{title}</li></ol>
        </nav>
      )}
      <div className="page-title">
        <div>
          <h1 ref={heading} tabIndex={-1}>{title}</h1>
          {lead && <p className="lead">{lead}</p>}
        </div>
        {children && <div className="actions">{children}</div>}
      </div>
    </header>
  );
}

export function Section({ title, note, action, children, id }: { title: string; note?: ReactNode; action?: ReactNode; children: ReactNode; id?: string }) {
  const auto = useId();
  return (
    <section className="block" aria-labelledby={id ?? auto}>
      <div className="block-head"><h2 id={id ?? auto}>{title}</h2>{action}</div>
      {note && <p className="note">{note}</p>}
      {children}
    </section>
  );
}

/** Closes on a press outside, not on blur alone: Safari does not focus the button being pressed, so blur would swallow the press. */
export function Menu({ summary, className = "", children }: { summary: ReactNode; className?: string; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const outside = (e: PointerEvent) => { if (ref.current?.open && !ref.current.contains(e.target as Node)) ref.current.open = false; };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);
  return (
    <details ref={ref} className={`menu ${className}`} onBlur={(e) => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false; }}
      onKeyDown={(e) => { if (e.key === "Escape") { e.currentTarget.open = false; e.currentTarget.querySelector("summary")?.focus(); } }}>
      {summary}<div className="menu-pop">{children}</div>
    </details>
  );
}

type Tone = "info" | "warn" | "error" | "good";
export function Notice({ tone = "info", title, children, action, live }: { tone?: Tone; title?: string; children?: ReactNode; action?: ReactNode; live?: boolean }) {
  return (
    <div className={`notice ${tone}`} role={tone === "error" ? "alert" : live ? "status" : undefined}>
      <div>{title && <strong>{title}</strong>}{children && <div>{children}</div>}</div>
      {action && <div className="actions">{action}</div>}
    </div>
  );
}

const PLACE: Record<string, string> = { offline: "Sin conexión con Cauce", forbidden: "Tu perfil no tiene este permiso", period_closed: "Periodo cerrado" };

export function Problem({ error, retry, children }: { error: ApiError | null; retry?: () => void; children?: ReactNode }) {
  if (!error) return null;
  const fields = Object.entries(error.fields);
  return (
    <Notice tone="error" title={PLACE[error.code]} action={<>{children}{retry && <Button onClick={retry}>Reintentar</Button>}</>}>
      <p>{error.message}</p>
      {fields.length > 0 && !(fields.length === 1 && fields[0]![1] === error.message) && <ul>{fields.map(([k, v]) => <li key={k}>{v}</li>)}</ul>}
      {error.nextAction && <p>{error.nextAction}</p>}
      {error.status >= 500 && error.support && <p className="small">Identificador de soporte: {error.support}</p>}
    </Notice>
  );
}

/** Loading, failed and ready, always with a way forward. */
export function Loaded<T>({ query, children, what = "la información" }: {
  query: { data: T | undefined; error: ApiError | null; refetch: () => unknown }; children: (data: T) => ReactNode; what?: string;
}) {
  if (query.data !== undefined && !(query.error && query.error.status === 404)) return <>{query.error && <Problem error={query.error} retry={() => void query.refetch()} />}{children(query.data)}</>;
  if (query.error) return <Problem error={query.error} retry={() => void query.refetch()} />;
  return <p className="loading" role="status">Cargando {what}</p>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><p className="strong">{title}</p>{children && <div className="actions">{children}</div>}</div>;
}

const TONES: Record<string, Tone> = {
  posted: "good", approved: "good", confirmed: "good", reconciled: "good", matched: "good", registered: "good", paid: "good", accepted: "good",
  done: "good", resolved: "good", verified: "good", validated: "good", issued: "good", current: "good", active: "good", filed: "good", ok: "good", closed: "good",
  review: "warn", compare: "warn", conflict: "warn", returned: "warn", unknown: "warn", pending: "warn", partial: "warn", exception: "warn", held: "warn",
  sent: "warn", unverified: "warn", needs_format: "warn", waiting: "warn", example: "warn", disputed: "warn", missing: "warn",
  rejected: "error", failed: "error", blocked: "error", reversed: "error",
};
export const Status = ({ value, label }: { value: string; label: string }) => <span className={`status ${TONES[value] ?? "info"}`}>{label}</span>;

/** On a phone a dialog is a sheet: it follows the finger, keeps its speed when released and can be caught mid-flight. */
function asSheet(el: HTMLDialogElement, close: () => void) {
  const matches = (q: string) => typeof matchMedia === "function" && matchMedia(q).matches;
  const phone = () => matches("(max-width: 47.99rem)");
  const head = el.querySelector<HTMLElement>(".dialog-head")!;
  let frame = 0, start = 0, base = 0, y = 0, held = false, moving = false, trail: [number, number][] = [];
  const put = (to: number) => { y = to; el.style.transform = to ? `translateY(${to}px)` : ""; el.style.setProperty("--shown", String(Math.min(1, Math.max(0, 1 - to / el.offsetHeight)))); };
  /** Takes over from wherever the sheet is on screen, not from where it was going. */
  const take = () => { cancelAnimationFrame(frame); const now = new DOMMatrixReadOnly(getComputedStyle(el).transform).m42; el.style.animation = "none"; put(now); return now; };
  const spring = (to: number, speed: number, done?: () => void) => {
    if (matches("(prefers-reduced-motion: reduce)")) { put(to); done?.(); return; }
    const w = 2 * Math.PI / 0.35, x = y - to, c = speed + w * x, t0 = performance.now();
    const step = (now: number) => {
      const t = Math.max(0, now - t0) / 1000, left = (x + c * t) * Math.exp(-w * t);
      if (t > 0.05 && Math.abs(left) < 0.5) { put(to); done?.(); return; }
      put(to + left); frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  };
  const down = (e: PointerEvent) => { if (!phone() || !e.isPrimary) return; base = take(); start = e.clientY; held = true; moving = false; trail = [[e.timeStamp, e.clientY]]; };
  const move = (e: PointerEvent) => {
    if (!held || (!moving && Math.abs(e.clientY - start) < 8)) return;
    if (!moving) { moving = true; start = e.clientY; head.setPointerCapture(e.pointerId); }
    trail = [...trail.filter(([t]) => e.timeStamp - t < 100), [e.timeStamp, e.clientY]];
    const to = base + e.clientY - start, h = el.offsetHeight;
    put(to < 0 ? (to * h * 0.2) / (h - 0.2 * to) : to); // past the top it resists
  };
  const up = (e: PointerEvent) => {
    if (!held) return;
    held = false;
    const [t, at] = trail[0]!, speed = moving && e.type === "pointerup" ? ((e.clientY - at) / Math.max(1, e.timeStamp - t)) * 1000 : 0;
    if (y + speed * 0.499 > el.offsetHeight / 2) spring(el.offsetHeight, speed, close); else spring(0, speed); // where the throw would land
  };
  head.addEventListener("pointerdown", down); head.addEventListener("pointermove", move); head.addEventListener("pointerup", up); head.addEventListener("pointercancel", up);
  return { leave: () => { if (phone()) { take(); spring(el.offsetHeight, 0, close); } else close(); }, stop: () => cancelAnimationFrame(frame) };
}

export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const close = useRef(onClose);
  close.current = onClose;
  const leave = useRef(onClose);
  useEffect(() => {
    const el = ref.current!;
    const before = document.activeElement as HTMLElement | null;
    if (!el.open) el.showModal();
    const sheet = asSheet(el, () => close.current());
    leave.current = sheet.leave;
    return () => { sheet.stop(); el.close(); before?.isConnected && before.focus(); };
  }, []);
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} aria-labelledby={id} onCancel={(e) => { if (e.target === ref.current) { e.preventDefault(); leave.current(); } }}>
      <div className="dialog-head"><h2 id={id}>{title}</h2><Button kind="quiet" onClick={() => leave.current()}>Cerrar</Button></div>
      {children}
    </dialog>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: { key: string; label: string; count?: number }[]; value: string; onChange: (key: string) => void }) {
  // Past a handful, the rest go in a list: twenty tabs hide more than they show.
  const room = useNarrow() ? 3 : 5;
  const shown = tabs.length <= room + 1 ? tabs : tabs.slice(0, room);
  const rest = tabs.slice(shown.length);
  return (
    <div className="tabs" role="group" aria-label="Vistas de esta página">
      {shown.map((t) => (
        <button key={t.key} type="button" aria-pressed={t.key === value} onClick={() => onChange(t.key)}>
          {t.label}{t.count !== undefined && <span className="count">{t.count}</span>}
        </button>
      ))}
      {rest.length > 0 && <select aria-label="Otras vistas" className={rest.some((t) => t.key === value) ? "on" : ""} value={rest.some((t) => t.key === value) ? value : ""} onChange={(e) => onChange(e.target.value)}>
        <option value="" disabled>Ver más</option>{rest.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select>}
    </div>
  );
}

export function useMedia(query: string) {
  const [on, set] = useState(() => typeof matchMedia === "function" && matchMedia(query).matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const m = matchMedia(query);
    const fn = () => set(m.matches);
    m.addEventListener("change", fn);
    return () => m.removeEventListener("change", fn);
  }, [query]);
  return on;
}
export const useNarrow = () => useMedia("(max-width: 47.99rem)");

/** `brief` columns stay in view under the name on a phone; "named" ones keep their label. */
export interface Column<T> { key: string; label: string; money?: boolean; brief?: boolean | "named"; render: (row: T) => ReactNode }

/** A table on wide screens. On a phone each row opens; its name, value and action stay visible. */
export function Table<T>({ rows, columns, id, caption, main, foot, action }: {
  rows: T[]; columns: Column<T>[]; id: (row: T, i: number) => string; caption: string; main?: string; foot?: ReactNode[]; action?: (row: T) => ReactNode;
}) {
  const narrow = useNarrow();
  const [first, ...rest] = columns;
  if (!first) return null;
  if (narrow) {
    const amount = columns.find((c) => c.key === main) ?? [...rest].reverse().find((c) => c.money);
    const brief = rest.filter((c) => c.brief && c !== amount);
    const inside = rest.filter((c) => c !== amount && !c.brief);
    return (
      <ul className="cards" aria-label={caption}>
        {rows.map((r, i) => (
          <li key={id(r, i)}>
            <div className="card-top"><div className="card-name">{first.render(r)}</div>{amount && <div className="card-amount"><span className="small">{amount.label}</span> {amount.render(r)}</div>}</div>
            {brief.length > 0 && <p className="card-brief">{brief.map((c) => <span key={c.key}><span className={c.brief === "named" ? "" : "sr-only"}>{c.label}: </span>{c.render(r)}</span>)}</p>}
            {inside.length > 0 && (
              <details><summary>Ver detalle</summary><dl>{inside.map((c) => <div key={c.key}><dt>{c.label}</dt><dd>{c.render(r)}</dd></div>)}</dl></details>
            )}
            {action && <div className="actions">{action(r)}</div>}
          </li>
        ))}
        {foot && <li className="card-total"><strong>{foot[0]}</strong>{columns.slice(1).map((c, i) => foot[i + 1] ? <span key={c.key}><span className="small">{c.label}</span> {foot[i + 1]}</span> : null)}</li>}
      </ul>
    );
  }
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={caption}>
      <table>
        <caption className="sr-only">{caption}</caption>
        <thead><tr>{columns.map((c) => <th key={c.key} scope="col" className={c.money ? "right" : ""}>{c.label}</th>)}{action && <th scope="col"><span className="sr-only">Acciones</span></th>}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={id(r, i)}>
              {columns.map((c, n) => n === 0 ? <th key={c.key} scope="row">{c.render(r)}</th> : <td key={c.key} className={c.money ? "right" : ""}>{c.render(r)}</td>)}
              {action && <td className="right">{action(r)}</td>}
            </tr>
          ))}
        </tbody>
        {foot && <tfoot><tr>{foot.map((f, i) => i === 0 ? <th key={i} scope="row">{f}</th> : <td key={i} className={columns[i]?.money ? "right" : ""}>{f}</td>)}{action && <td />}</tr></tfoot>}
      </table>
    </div>
  );
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="facts">{items.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

/** Announces results to people who cannot see them change. */
let say: (text: string) => void = () => {};
export const announce = (text: string) => say(text);
export function Announcer() {
  const [text, set] = useState("");
  useEffect(() => {
    say = (t) => set(t);
    return () => { say = () => {}; };
  }, []);
  useEffect(() => {
    if (!text) return;
    const t = setTimeout(() => set(""), 7000);
    return () => clearTimeout(t);
  }, [text]);
  return <div className={`toast${text ? " on" : ""}`} role="status" aria-live="polite">{text}</div>;
}
