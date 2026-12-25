import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Controller, useForm, type DefaultValues, type FieldErrors } from "react-hook-form";
import { z } from "zod";
import { ApiError } from "../api";
import { useApp, useData } from "../app";
import { decimal, moment, parseNumber } from "../format";
import type { Field, Page, Row } from "../types";
import { Button, Dialog, Notice, Problem } from "./base";

type Values = Record<string, unknown>;

// --- From described fields to a schema -------------------------------------------------------------------------------
const NUMBER = "Escribe el valor con puntos para los miles y coma para los decimales. Ejemplo: 1.250.000";
const NEEDED = "Completa este dato.";

function rule(f: Field): z.ZodType {
  const text = z.string();
  switch (f.type) {
    case "money":
    case "decimal":
      return text.transform((v, ctx) => {
        const n = parseNumber(v);
        if (n === null) ctx.addIssue({ code: "custom", message: NUMBER });
        else if (n === "" && f.required) ctx.addIssue({ code: "custom", message: NEEDED });
        return n === "" ? undefined : n;
      });
    case "integer":
      return text.transform((v, ctx) => {
        if (v === "" && !f.required) return undefined;
        if (!/^\d+$/.test(v)) ctx.addIssue({ code: "custom", message: "Escribe un número entero." });
        return Number(v);
      });
    case "boolean":
      return z.boolean();
    case "refs":
      return z.array(z.any());
    case "list":
      return text.transform((v, ctx) => {
        const out = v.split(/[\n,;]+/).map((x) => x.trim()).filter(Boolean);
        if (f.required && !out.length) ctx.addIssue({ code: "custom", message: NEEDED });
        return out;
      });
    case "rows": {
      const rows = z.array(z.object(shape(f.fields ?? [])));
      return f.required ? rows.min(1, "Agrega al menos una línea.") : rows;
    }
    case "date":
    case "datetime":
    case "ref":
      return text.transform((v, ctx) => {
        if (f.required && !v) ctx.addIssue({ code: "custom", message: f.type === "ref" ? "Elige una opción de la lista." : "Elige la fecha." });
        return v || null;
      });
    default:
      return f.required ? text.trim().min(1, f.type === "choice" ? "Elige una opción." : NEEDED) : text.trim();
  }
}
const shape = (fields: Field[]) => Object.fromEntries(fields.map((f) => [f.key, rule(f)]));

const localNumber = (v: unknown) => (v === null || v === undefined || v === "" ? "" : decimal(String(v)));

export function toInput(f: Field, v: unknown): unknown {
  if (f.type === "boolean") return Boolean(v ?? f.default ?? false);
  if (f.type === "refs") return Array.isArray(v) ? v : [];
  if (f.type === "rows") return Array.isArray(v) ? v.map((r: Values) => blank(f.fields ?? [], r)) : f.required ? [blank(f.fields ?? [], {})] : [];
  if (f.type === "money" || f.type === "decimal") return localNumber(v ?? f.default);
  if (f.type === "list") return Array.isArray(v) ? v.join("\n") : "";
  return String(v ?? f.default ?? "");
}
const blank = (fields: Field[], from: Values) => Object.fromEntries(fields.map((f) => [f.key, toInput(f, from[f.key])]));

/** Leaves out what the person did not fill in, so the server applies its own defaults. */
function clean(fields: Field[], v: Values, keepEmpty: boolean): Values {
  const out: Values = {};
  for (const f of fields) {
    const x = v[f.key];
    if (f.type === "rows" && Array.isArray(x)) out[f.key] = x.map((r: Values) => clean(f.fields ?? [], r, false));
    else if (x === undefined || x === null || x === "") {
      if (keepEmpty) out[f.key] = ["text", "longtext", "choice", "email", "url"].includes(f.type) ? "" : null;
    } else out[f.key] = x;
  }
  return out;
}

// --- One field -------------------------------------------------------------------------------------------------------
export function FieldShell({ label, help, error, required, children, id }: { label: string; help?: string; error?: string; required?: boolean; children: ReactNode; id: string }) {
  return (
    <div className={`field${error ? " wrong" : ""}`}>
      <label htmlFor={id}>{label}{!required && <span className="optional"> (opcional)</span>}</label>
      {help && <p id={`${id}-help`} className="small">{help}</p>}
      {children}
      {error && <p id={`${id}-error`} className="field-error">{error}</p>}
    </div>
  );
}
const described = (id: string, help?: string, error?: string) => ({
  id, "aria-invalid": error ? true : undefined,
  "aria-describedby": [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(" ") || undefined,
});

export function Input({ field, value, onChange, error, labelOf }: { field: Field; value: unknown; onChange: (v: unknown) => void; error?: string; labelOf?: string }) {
  const id = useId();
  const { meta } = useApp();
  const props = described(id, field.help, error);
  const shell = (children: ReactNode) => <FieldShell id={id} label={field.label} help={field.help} error={error} required={field.required}>{children}</FieldShell>;
  const text = (value as string) ?? "";
  switch (field.type) {
    case "boolean":
      return (
        <div className="field check">
          <input type="checkbox" {...props} checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
          <label htmlFor={id}>{field.label}</label>
          {field.help && <p id={`${id}-help`} className="small">{field.help}</p>}
        </div>
      );
    case "choice": {
      const choices = (field.choices ?? []).filter((c) => c.value !== "");
      if (choices.length <= 4 && field.required)
        return (
          <fieldset className={`field${error ? " wrong" : ""}`} aria-describedby={props["aria-describedby"]}>
            <legend>{field.label}</legend>
            {field.help && <p id={`${id}-help`} className="small">{field.help}</p>}
            <div className="options">{choices.map((c) => <label key={c.value} className="option"><input type="radio" name={id} checked={text === c.value} onChange={() => onChange(c.value)} />{c.label}</label>)}</div>
            {error && <p id={`${id}-error`} className="field-error">{error}</p>}
          </fieldset>
        );
      return shell(
        <select {...props} value={text} onChange={(e) => onChange(e.target.value)}>
          <option value="">{field.required ? "Elige una opción" : "Sin definir"}</option>
          {choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>,
      );
    }
    case "longtext":
      return shell(<textarea {...props} rows={3} value={text} onChange={(e) => onChange(e.target.value)} />);
    case "list":
      return shell(<><textarea {...props} rows={5} value={text} onChange={(e) => onChange(e.target.value)} /><p className="small">Escribe uno por línea.</p></>);
    case "money":
      return shell(<div className="affix"><span aria-hidden="true">$</span><input {...props} inputMode="decimal" autoComplete="off" className="right" value={text} onChange={(e) => onChange(e.target.value)} onBlur={() => { const n = parseNumber(text); if (n) onChange(localNumber(n)); }} /></div>);
    case "decimal":
      return shell(<input {...props} inputMode="decimal" autoComplete="off" className="right" value={text} onChange={(e) => onChange(e.target.value)} />);
    case "integer":
      return shell(<input {...props} inputMode="numeric" autoComplete="off" value={text} onChange={(e) => onChange(e.target.value)} />);
    case "date":
      return shell(<input type="date" {...props} value={text.slice(0, 10)} onChange={(e) => onChange(e.target.value)} />);
    case "datetime":
      return shell(<input type="datetime-local" {...props} value={text.slice(0, 16)} onChange={(e) => onChange(e.target.value)} />);
    case "ref":
      if (field.resource === "members")
        return shell(
          <select {...props} value={text} onChange={(e) => onChange(e.target.value)}>
            <option value="">Elige una persona</option>
            {meta.people.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>,
        );
      return shell(<RefPicker resource={field.resource ?? ""} value={text} initialLabel={labelOf} onChange={onChange} aria={props} />);
    case "refs": {
      const chosen = value as unknown[];
      return (
        <fieldset className="field"><legend>{field.label}</legend>
          <div className="options">{meta.people.map((p) => <label key={p.id} className="option"><input type="checkbox" checked={chosen.includes(p.id)} onChange={(e) => onChange(e.target.checked ? [...chosen, p.id] : chosen.filter((x) => x !== p.id))} />{p.label}</label>)}</div>
        </fieldset>
      );
    }
    case "rows":
      return <Rows field={field} value={value as Values[]} onChange={onChange} error={error} />;
    case "json":
      return null;
    default:
      return shell(<input {...props} type={field.type === "email" ? "email" : field.type === "url" ? "url" : "text"} autoComplete="off" value={text} onChange={(e) => onChange(e.target.value)} />);
  }
}

function Rows({ field, value, onChange, error }: { field: Field; value: Values[]; onChange: (v: unknown) => void; error?: string }) {
  const fields = field.fields ?? [];
  return (
    <fieldset className="field rows"><legend>{field.label}</legend>
      {value.map((row, i) => (
        <div key={i} className="row-edit" role="group" aria-label={`Línea ${i + 1}`}>
          {fields.map((f) => <Input key={f.key} field={f} value={row[f.key]} onChange={(v) => onChange(value.map((r, n) => (n === i ? { ...r, [f.key]: v } : r)))} />)}
          <Button kind="quiet" onClick={() => onChange(value.filter((_, n) => n !== i))} aria-label={`Quitar la línea ${i + 1}`}>Quitar</Button>
        </div>
      ))}
      <Button onClick={() => onChange([...value, blank(fields, {})])}>Agregar línea</Button>
      {error && <p className="field-error">{error}</p>}
    </fieldset>
  );
}

/** Type to search, arrows to move, Enter to choose. */
export function RefPicker({ resource, value, initialLabel, onChange, aria, filters = "" }: {
  resource: string; value: string; initialLabel?: string; onChange: (id: string, row?: Row) => void; aria: { id: string }; filters?: string;
}) {
  const { meta } = useApp();
  const info = meta.resources[resource];
  const [text, setText] = useState(initialLabel ?? "");
  const [typed, setTyped] = useState("");
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const [creating, setCreating] = useState(false);
  const chosen = useRef(value && initialLabel ? value : "");
  const list = useData<Page>(open && info ? `${resource}?page_size=12${filters}${typed ? `&q=${encodeURIComponent(typed)}` : ""}` : null);
  const missing = useData<Row>(value && value !== chosen.current && info ? `${resource}/${value}` : null);
  useEffect(() => { if (missing.data && missing.data.id === value) { setText(missing.data.label); chosen.current = value; } }, [missing.data, value]);
  useEffect(() => { if (!value && chosen.current) { chosen.current = ""; setText(""); } }, [value]);
  if (!info) return <p className="small">Tu perfil no puede consultar esta lista. Pide ayuda a quien administra Cauce.</p>;
  const rows = open ? (list.data?.results ?? []) : [];
  const pick = (r: Row) => { chosen.current = r.id; setText(r.label); setTyped(""); setOpen(false); onChange(r.id, r); };
  return (
    <div className="picker" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) { setOpen(false); if (!value) setText(""); } }}>
      <input {...aria} type="text" role="combobox" aria-expanded={open} aria-controls={`${aria.id}-list`} aria-autocomplete="list" autoComplete="off"
        aria-activedescendant={open && rows[at] ? `${aria.id}-${at}` : undefined} value={text} placeholder={`Busca ${info.singular}`}
        onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
        onChange={(e) => { setText(e.target.value); setTyped(e.target.value); setOpen(true); setAt(0); if (value) { chosen.current = ""; onChange(""); } }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setOpen(true); setAt((n) => Math.max(0, Math.min(rows.length - 1, n + (e.key === "ArrowDown" ? 1 : -1)))); }
          else if (e.key === "Enter" && open && rows[at]) { e.preventDefault(); pick(rows[at]); }
          else if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); setOpen(false); }
        }} />
      {open && (
        <div className="picker-pop">
          <ul role="listbox" id={`${aria.id}-list`} aria-label={info.label}>
            {rows.map((r, i) => <li key={r.id} id={`${aria.id}-${i}`} role="option" aria-selected={i === at} onMouseDown={(e) => { e.preventDefault(); pick(r); }}>{r.label}</li>)}
          </ul>
          {!rows.length && <p className="small" role="status">{list.isFetching ? "Buscando" : "No hay resultados."}</p>}
          {info.can_create && <Button kind="quiet" onMouseDown={(e) => e.preventDefault()} onClick={() => { setOpen(false); setCreating(true); }}>Crear {info.singular}</Button>}
        </div>
      )}
      {creating && <CreateDialog resource={resource} initial={{ name: typed }} onClose={() => setCreating(false)} onCreated={pick} />}
    </div>
  );
}

export function CreateDialog({ resource, initial, onClose, onCreated, fixed }: { resource: string; initial?: Values; fixed?: Values; onClose: () => void; onCreated: (r: Row) => void }) {
  const { api, meta } = useApp();
  const info = meta.resources[resource]!;
  const fields = info.fields.filter((f) => f.editable && !(fixed && f.key in fixed));
  return (
    <Dialog title={`Crear ${info.singular}`} onClose={onClose} wide>
      {info.help && <p>{info.help}</p>}
      <RecordForm fields={fields} initial={initial} submit="Guardar" onCancel={onClose}
        onSubmit={async (v, key) => { const r = await api.create(resource, { ...v, ...fixed }, key); onCreated(r); onClose(); }} />
    </Dialog>
  );
}

// --- Drafts ----------------------------------------------------------------------------------------------------------
type DraftState = { kind: "idle" | "saving" | "failed" } | { kind: "saved"; at: string };

/** Unfinished work goes to the local server, never to the browser's storage. */
export function useDraft(key: string | undefined, onLoad: (data: Values) => void) {
  const { api } = useApp();
  const [state, setState] = useState<DraftState>({ kind: "idle" });
  const [restored, setRestored] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const latest = useRef<Values | null>(null);
  const load = useRef(onLoad);
  load.current = onLoad;
  useEffect(() => {
    if (!key) return;
    let on = true;
    api.get<{ data: Values | null; updated_at: string | null }>(`drafts/${key}`).then((d) => {
      if (on && d.data && !latest.current) { load.current(d.data); setRestored(true); setState({ kind: "saved", at: d.updated_at ?? "" }); }
    }, () => {});
    return () => { on = false; clearTimeout(timer.current); if (latest.current) void push(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  async function push() {
    if (!key || !latest.current) return;
    const data = latest.current;
    setState({ kind: "saving" });
    try {
      const r = await api.put<{ updated_at: string }>(`drafts/${key}`, data);
      if (latest.current === data) latest.current = null;
      setState({ kind: "saved", at: r.updated_at });
    } catch {
      setState({ kind: "failed" });
    }
  }
  const save = (data: Values) => { if (!key) return; latest.current = data; clearTimeout(timer.current); timer.current = setTimeout(() => void push(), 700); };
  const drop = async () => { clearTimeout(timer.current); latest.current = null; setRestored(false); setState({ kind: "idle" }); if (key) await api.remove(`drafts/${key}`).catch(() => {}); };
  return { state, restored, save, drop, retry: push };
}

export function DraftLine({ draft, onReset }: { draft: ReturnType<typeof useDraft>; onReset?: () => void }) {
  const { state } = draft;
  if (state.kind === "failed") return <Notice tone="warn" live action={<Button onClick={() => void draft.retry()}>Reintentar</Button>}>Este cambio todavía no se ha guardado.</Notice>;
  return (
    <p className="small draft" role="status">
      {state.kind === "saving" ? "Guardando borrador" : state.kind === "saved" ? `Borrador guardado. ${moment(state.at)}` : ""}
      {draft.restored && onReset && <> <button type="button" className="link" onClick={onReset}>Empezar de cero</button></>}
    </p>
  );
}

// --- The form --------------------------------------------------------------------------------------------------------
export function RecordForm({ fields, initial = {}, submit, onSubmit, onCancel, draftKey, partial, children, danger }: {
  fields: Field[]; initial?: Values; submit: string; onSubmit: (values: Values, key: string) => Promise<unknown>; onCancel?: () => void;
  draftKey?: string; partial?: boolean; children?: ReactNode; danger?: boolean;
}) {
  const start = useRef(blank(fields, initial)).current;
  const schema = useRef(z.object(shape(fields))).current;
  const form = useForm<Values>({ defaultValues: start as DefaultValues<Values>, resolver: zodResolver(schema) as never });
  const [error, setError] = useState<ApiError | null>(null);
  const key = useRef({ digest: "", key: "" });
  const draft = useDraft(draftKey, (d) => form.reset({ ...start, ...d }, { keepDefaultValues: true }));
  const { advanced } = useApp();
  const [more, setMore] = useState(false);
  useEffect(() => { const s = form.watch((v) => draft.save(v as Values)); return () => s.unsubscribe(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const box = useRef<HTMLFormElement>(null);
  const tries = form.formState.submitCount;
  useEffect(() => { if (tries) box.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(); }, [tries, error]);

  const send = form.handleSubmit(async (v) => {
    let body = clean(fields, v as Values, Boolean(partial));
    if (partial) {
      const dirty = form.formState.dirtyFields;
      body = Object.fromEntries(Object.entries(body).filter(([k]) => dirty[k]));
    }
    const digest = JSON.stringify(body);
    if (key.current.digest !== digest) key.current = { digest, key: crypto.randomUUID() };
    setError(null);
    try {
      await onSubmit(body, key.current.key);
      await draft.drop();
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      setError(e);
      for (const [k, message] of Object.entries(e.fields)) {
        const name = k.split(".")[0]!;
        if (fields.some((f) => f.key === name)) form.setError(name, { message });
      }
    }
  }, () => setMore(true));

  const visible = (f: Field) => f.type !== "json" && f.editable;
  // Guided level: first what is needed, the rest one step away.
  const needed = fields.filter((f) => visible(f) && (advanced || f.required || fields.length <= 6 || Boolean(initial[f.key])));
  const rest = fields.filter((f) => visible(f) && !needed.includes(f));
  const errors: FieldErrors = form.formState.errors;
  const count = Object.keys(errors).length;
  const draw = (f: Field) => (
    <Controller key={f.key} control={form.control} name={f.key}
      render={({ field }) => <Input field={f} value={field.value} onChange={field.onChange} error={errors[f.key]?.message as string | undefined ?? (errors[f.key] ? "Revisa los datos de estas líneas." : undefined)} labelOf={initial[`${f.key}__label`] as string | undefined} />} />
  );
  return (
    <form ref={box} onSubmit={(e) => { e.stopPropagation(); void send(e); }} noValidate className="form">
      {count > 0 && !error && <Notice tone="error">Revisa {count === 1 ? "el campo marcado" : `los ${count} campos marcados`}.</Notice>}
      <Problem error={error} />
      <div className="fields">{needed.map(draw)}</div>
      {rest.length > 0 && <details open={more} onToggle={(e) => setMore(e.currentTarget.open)}><summary>Agregar más datos ({rest.length})</summary><div className="fields">{rest.map(draw)}</div></details>}
      {children}
      {draftKey && <DraftLine draft={draft} onReset={() => { form.reset(start); void draft.drop(); }} />}
      <div className="form-foot">
        <button type="submit" className={`btn ${danger ? "danger" : "primary"}`} disabled={form.formState.isSubmitting}>{form.formState.isSubmitting ? "Guardando…" : submit}</button>
        {onCancel && <Button kind="quiet" onClick={onCancel}>Cancelar</Button>}
      </div>
    </form>
  );
}
