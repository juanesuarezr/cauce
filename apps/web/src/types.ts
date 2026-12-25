export type FieldType =
  | "text" | "longtext" | "money" | "decimal" | "integer" | "date" | "datetime" | "boolean" | "choice" | "ref" | "refs"
  | "email" | "url" | "json" | "list" | "rows";

export interface Field {
  key: string;
  label: string;
  type: FieldType;
  required: boolean;
  editable: boolean;
  help: string;
  choices?: { value: string; label: string }[];
  resource?: string;
  default?: string | number | boolean;
  fields?: Field[];
}

export interface Action {
  path: string;
  label: string;
  effect: string;
  when: Record<string, string | boolean>;
  risky: boolean;
  fields: Field[];
}

export interface ResourceMeta {
  label: string;
  singular: string;
  help: string;
  section: string;
  list_fields: string[];
  filters: string[];
  search: boolean;
  actions: Action[];
  extra: string[];
  can_create: boolean;
  can_edit: boolean;
  fields: Field[];
}

export interface Org {
  id: string;
  name: string;
  legal_name: string;
  nit: string;
  municipality: string;
  mode: "real" | "practice";
  lines: string[];
  fiscal_profile: Record<string, string>;
  policies: Record<string, string | boolean>;
  version: number;
  currency: string;
}

export interface Meta {
  org: Org;
  me: { membership: string; name: string; roles: string[]; role_labels: string[]; caps: string[] };
  resources: Record<string, ResourceMeta>;
  roles: Record<string, string>;
  lines: Record<string, string>;
  people: { id: number; membership: string; label: string; roles: string[] }[];
  personas: { id: string; name: string; roles: string[] }[];
}

export interface Session {
  version: string;
  server: boolean;
  demo?: boolean;
  visitor?: boolean;
  assistants?: boolean;
  setup_needed: boolean;
  launched: boolean;
  authenticated: boolean;
  csrf: string;
  idle_minutes: number;
  user?: { id: number; name: string; username: string; detail_level: "guided" | "advanced" };
  companies?: { id: string; name: string; mode: "real" | "practice"; lines: string[] }[];
  recovery_code?: string;
}

/** Records come from the resource engine; their fields are described by `Meta`, not by a fixed type. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Row = Record<string, any> & { id: string; version: number; label: string; can_edit: boolean };

export interface Page<T = Row> {
  count: number;
  page: number;
  page_size: number;
  results: T[];
}
