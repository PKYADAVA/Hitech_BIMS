/**
 * What the server's Layer manifest says (see layer/api.py on the backend).
 *
 * Nothing in this folder knows a Layer document by name. The menu, every form's fields, labels,
 * required marks, dropdown sources and the workflow buttons all arrive in these shapes, so a new
 * field or a whole new document on the server shows up here without a new build. Only a field
 * *type* this app cannot draw would need one (the list the server sends in `field_types`).
 */

export type LayerFieldType =
  | "text" | "textarea" | "number" | "decimal" | "date" | "time" | "boolean" | "select" | "photo" | "file";

export interface LayerOption {
  value: number | string;
  label: string;
  /** Foreign keys of this row (a shed's farm), so pickers can narrow each other offline. */
  refs?: Record<string, number | number[]>;
}

export interface LayerField {
  name: string;
  label: string;
  type: LayerFieldType;
  required: boolean;
  help?: string;
  initial?: unknown;
  /** API path of the choices, relative to /api/v1/ (a picker fed by the server). */
  options_url?: string;
  /** A short fixed list sent inline. */
  options?: { value: string; label: string }[];
  /** This picker is limited to rows sharing a link with the chosen value of another field. */
  /** `list` names a ref of the chosen row holding several values (a flock on two farms). */
  narrow?: { field: string; match: string; from: "value" | "refs"; list?: string };
  /** A coordinate the phone can fill from where it is. */
  gps?: "latitude" | "longitude";
  min?: number | string;
  max?: number | string;
  decimals?: number;
  max_length?: number;
  /** The heading this box sits under (a grade); boxes with the same heading are drawn together. */
  group?: string;
  /** This box is drawn only while the box of this name has something in it. */
  only_with?: string;
}

/** What an entry form shows about the flock, shed or day it is for: [label, value, is a problem] rows and notes. */
export interface LayerContext {
  title: string;
  items: [string, string, boolean][];
  notes: { text: string; url: string; problem: boolean }[];
}

export interface LayerActions {
  add: boolean;
  edit: boolean;
  delete: boolean;
}

/** What the server allows on a record that takes files. */
export interface LayerAttachmentRules {
  max_mb: number;
  max_files: number;
  /** A farm asks what each paper is; documents ask nothing. */
  kinds: { value: string; label: string }[];
  default_kind: string;
  /** A new entry may be sent with its files in one request, so both are kept while there is no signal. */
  with_entry?: boolean;
}

/** What choosing one field fills in: field -> chosen value -> { other field: its value }. */
export type LayerFills = Record<string, Record<string, Record<string, unknown>>>;

/** "Several at once" on a tab: which fields are entered once, and which on every row. */
export interface LayerMultiRules {
  /** Where the rows are sent, relative to the API root. */
  path: string;
  common: string[];
  rows: string[];
  max_rows: number;
}

/** A question to put before a save: asked when ``when`` holds a value other than ``unless_same_as``'s. */
export interface LayerConfirm {
  when: string;
  unless_same_as?: string;
  title: string;
  message: string;
  /** Lines about what was chosen: for each, the text for the value held by ``field``. */
  describe?: { label: string; field: string; values: Record<string, string> }[];
}

export interface LayerBatchResult {
  saved: { id: number; title: string }[];
  count: number;
  posted: boolean;
  warnings: string[];
}

export interface LayerAttachment {
  id: string;
  url: string;
  name: string;
  caption: string;
  uploaded_by: string;
  uploaded_at: string;
  image: boolean;
}

export type LayerAttachKind = "docs" | "masters";

export interface LayerAttachmentState {
  attachments: LayerAttachment[];
  can_attach: boolean;
  can_detach: boolean;
}

export interface LayerItem {
  attachments?: LayerAttachmentRules;
  kind: "doc" | "master" | "report";
  key: string;
  title: string;
  tab: string;
  icon: string;
  /** A MaterialCommunityIcons name for the item's tile. */
  app_icon?: string;
  actions: LayerActions;
  columns?: string[];
  number_field?: string;
  quick_post?: boolean;
  may_post?: boolean;
  fields?: LayerField[];
  preview_narration?: boolean;
  /** The form can show the figures of its flock, shed or day while it is filled in (see fetchContext). */
  context?: boolean;
  fills?: LayerFills;
  confirms?: LayerConfirm[];
  multi?: LayerMultiRules | null;
  /** A new entry may carry the phone's position. */
  location?: boolean;
  /** A master with a page of its own (a flock), as an API path with "{id}". */
  record_page?: string;
}

/** Where a tap on a server-drawn page leads. */
export interface LayerTarget {
  screen: "page" | "form" | "list" | "detail" | "report";
  path?: string;
  title?: string;
  kind?: "doc" | "master";
  key?: string;
  id?: number;
  tab?: string;
  /** Values a new entry starts with (the flock it was opened from). */
  initial?: Record<string, unknown>;
}

export interface LayerBlockRow {
  title: string;
  subtitle?: string;
  badge?: string;
  tone?: string;
  go?: LayerTarget;
}

export interface LayerBlockItem {
  label: string;
  value?: string;
  tone?: string;
  icon?: string;
  go?: LayerTarget;
}

/** One block of a server-drawn page. Which members are set depends on `type`. */
export interface LayerBlock {
  type: string;
  title?: string;
  text?: string;
  tone?: string;
  items?: LayerBlockItem[];
  /** "list" blocks hold rows; "facts" blocks hold [label, value] pairs. */
  rows?: (LayerBlockRow | [string, string])[];
  empty?: string;
  more?: string;
}

/** A page that takes a date says so; the day picked is sent back as the `param` query parameter. */
export interface LayerPageDate {
  param: string;
  /** The day the figures are for, and the server's today (YYYY-MM-DD). */
  value: string;
  today: string;
}

export interface LayerBlockPage {
  title: string;
  blocks: LayerBlock[];
  date?: LayerPageDate;
}

export interface LayerSection {
  label: string;
  /** A MaterialCommunityIcons name for the section's entry in the side list. */
  app_icon?: string;
  items: LayerItem[];
}

export interface LayerShortcut {
  kind: "doc" | "master";
  key: string;
  label: string;
  icon: string;
}

export interface LayerManifest {
  module: "layer";
  title: string;
  /** One line under the header, and the module's icon. */
  tagline?: string;
  icon?: string;
  /** The header's create button, when this user may add it. */
  primary?: { key: string; label: string } | null;
  /** The one list the bottom bar reaches directly. */
  shortcut?: LayerShortcut | null;
  /** Keys of the documents entered every day that this user may add, in order. */
  everyday?: string[];
  version: string;
  /** The module's dashboard page, when this user may open it. */
  dashboard?: { title: string; path: string } | null;
  sections: LayerSection[];
  field_types: string[];
  page_size: number;
  /** Workflow statuses, as [value, label], for the register's filter chips. */
  statuses?: [string, string][];
  unchanged?: boolean;
}

export interface LayerRow {
  id: number;
  number: string;
  date: string | null;
  status: string;
  status_label: string;
  cells: unknown[];
  /** The register's key figure for the row (birds, eggs, an amount). Absent from an older server. */
  figure?: { label: string; value: string | number } | null;
}

export interface LayerMasterRow {
  id: number;
  title: string;
  cells: unknown[];
}

export interface LayerDetail extends LayerRow {
  key: string;
  title: string;
  tab: string;
  values: Record<string, unknown>;
  display: Record<string, string>;
  rows: [string, string][];
  narration: string;
  stamps: { label: string; at: string; by: string }[];
  stock_links: { kind: string; document: string; item: string; quantity: unknown; rate: unknown }[];
  history: { action: string; at: string; by: string; reason: string; detail: string }[];
  actions: string[];
  can_edit: boolean;
  can_amend: boolean;
  can_remove: boolean;
  warnings?: string[];
  /** Saved as a draft because it could not be posted (other warnings concern its files). */
  not_posted?: boolean;
  changed?: boolean;
  location?: { text: string; map_url: string } | null;
  attachments?: LayerAttachment[];
  can_attach?: boolean;
  can_detach?: boolean;
}

export interface LayerMasterDetail {
  id: number;
  key: string;
  title: string;
  values: Record<string, unknown>;
  display: Record<string, string>;
  can_edit: boolean;
  can_remove: boolean;
  /** Extra steps the server offers on this record (a standard's Activate, New version). */
  actions?: { name: string; label: string }[];
  /** Why it cannot be edited, when it cannot; or, with needs_reason, the warning to show. */
  note?: string;
  /** This record is in use: changing or deleting it needs a reason (and the server logs it). */
  needs_reason?: boolean;
  /** The warning to show before deleting it. */
  delete_note?: string;
  attachments?: LayerAttachment[];
  can_attach?: boolean;
  can_detach?: boolean;
}

export interface LayerReportFilter {
  name: string;
  label: string;
  type: "select" | "date";
  options_url?: string;
}

export interface LayerReport {
  title: string;
  headers: string[];
  criteria: string;
  filters: LayerReportFilter[];
  /** The figures the website shows above the table, as [heading, value]. Absent from an older server. */
  totals?: [string, string][];
  rows: string[][];
}

export interface LayerFigure {
  label: string;
  value: number;
}

export interface LayerPage<T> {
  items: T[];
  page: number;
  total: number;
  hasNext: boolean;
}
