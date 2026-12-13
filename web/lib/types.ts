/**
 * Shapes of the JSON printed by the Chief command line.
 *
 * These mirror `chief explain --json`, `chief replay --json` and
 * `chief bench --json`. The web view only reads them: no field here is ever
 * derived or recomputed on the JavaScript side.
 */

export type DatasetSize = "1000" | "10000";

/** One row of `data/<size>/renewal/questions.jsonl`. */
export interface QuestionRow {
  id: string;
  org: string;
  viewer: string;
  task: string;
  at: string;
  text: string;
}

/** A staff member as the engine names them. */
export interface Person {
  id: string;
  name: string;
}

/** An instant as an India-time stamp and as words for the reader. */
export interface Moment {
  at: string;
  text: string;
}

/** An amount with its rate in basis points and as a percentage string. */
export interface Rate {
  amount: number;
  bps: number;
  percent: string;
}

/** A group the engine could not establish, with its reason. */
export interface Unavailable {
  available: false;
  reason: string;
}

// --- explain -----------------------------------------------------------------

export interface ExplainRefusal {
  access: { granted: false };
  simulated: boolean;
  question: { id: string; asked: Moment };
  message: string;
}

export type VerdictStatus = "not_reserved" | "reserved" | "window_missed" | "unknown";

export interface Verdict {
  status: VerdictStatus | string;
  headline: string;
  summary: string;
  missing: string[];
}

export interface Receipt {
  id: string;
  delivered: Moment | null;
  sender: Person | null;
  sender_role: string;
  timing: string;
}

export interface Buses {
  known: boolean;
  owner: Person | null;
  task_owner: Person | null;
  handoff: { id: string; accepted: Moment | null } | null;
  promise: { due: Moment | null; state: string; reason: string };
  desk: string | null;
  lot: string | null;
  hold_prefix: string | null;
  cutoff: Moment | null;
  minutes_to_cutoff: number | null;
  valid_request: string[];
  receipt: Receipt | null;
  attempts_set_aside: number;
}

export interface Rider {
  id: string;
  series: string;
  change_annual: number;
}

export interface Charges {
  available: true;
  source: string;
  original_annual: number;
  current_annual: number;
  riders: Rider[];
}

export interface Headline {
  fleet_only: Rate;
  real: Rate;
  left_out_annual: number;
  stated_in_letter: boolean;
}

export interface Offer {
  available: true;
  quote: string;
  revision: number;
  letter: string;
  received: Moment | null;
  fleet_annual: number;
  dispatch_annual: number;
  annual: number;
  mobilisation_once: number;
  year_one_total: number;
  increase: Rate;
  increase_over_original: Rate | null;
  headline: Headline | null;
}

export interface Policy {
  available: true;
  id: string;
  max_bps: number;
  max_percent: string;
  year_one_limit: number;
  over_limit: boolean;
  rate_over: boolean;
  year_one_over: boolean;
  year_one_excess: number | null;
}

export interface Vote {
  officer: Person | null;
  sign_off: string | null;
  decision: string | null;
  signed: Moment | null;
  must_say: string[];
  counts: boolean;
}

export interface SignOffs {
  quote: string | null;
  revision: number | null;
  vp: Vote;
  finance: Vote;
}

export interface Contact {
  paused: boolean;
  instruction: string | null;
  written: Moment | null;
  writer: Person | null;
  text: string | null;
}

export interface Price {
  charges: Charges | Unavailable;
  offer: Offer | Unavailable;
  policy: Policy | Unavailable;
  sign_offs: SignOffs | null;
  cleared: boolean;
  contact: Contact;
  authorises_agreement: boolean;
  caution: string;
}

export interface ReminderDecision {
  decision: string;
  label: string;
  text: string;
  ring: Moment | null;
  surface_now: boolean;
  ledger: string | null;
  live: boolean;
  ledger_owner: Person | null;
}

export interface NextStep {
  action: string;
  action_label: string;
  meaning: string;
  why: string;
  responsible: Partial<Person> & { role: string };
  owner: Person | null;
  reservation_open: boolean;
  reminder: ReminderDecision;
}

export interface EvidenceItem {
  section: string;
  table: string;
  record_id: string;
  claim: string;
}

export interface SetAsideRecord {
  record_id: string;
  detail: string;
}

export interface SetAsideReason {
  reason: string;
  count: number;
  records: SetAsideRecord[];
}

export interface SetAsideGroup {
  key: string;
  title: string;
  table: string;
  total: number;
  reasons: SetAsideReason[];
  more_reasons: number;
}

export interface TemptingMistake {
  kind: string;
  table: string;
  record_id: string;
  why_tempting: string;
  why_set_aside: string;
  if_counted: string;
}

export interface SetAside {
  total: number;
  tempting_mistake: TemptingMistake | null;
  groups: SetAsideGroup[];
}

export interface PreparedReminder {
  to: string;
  subject: string;
  body: string;
  status: string;
  owner: string | null;
  ring: string | null;
  action: string;
  next_action: string;
  surface_now: boolean;
}

export interface SupplierDraft {
  to: string;
  subject: string;
  body: string;
  status: string;
  sender_name: string;
}

export interface Prepared {
  simulated: boolean;
  note: string;
  reminder: PreparedReminder;
  supplier_draft: SupplierDraft | null;
  supplier_draft_withheld: string | null;
}

/** The five checker groups, shown verbatim. */
export type CheckerAnswer = Record<string, unknown>;

export interface ExplainGranted {
  access: { granted: true };
  simulated: boolean;
  question: {
    id: string;
    text: string;
    asked_by: Person | null;
    asked: Moment & { day: string };
    task: { id: string; title: string };
    cutoff: Moment | null;
    minutes_to_cutoff: number | null;
  };
  verdict: Verdict;
  buses: Buses;
  price: Price;
  next: NextStep;
  evidence: EvidenceItem[];
  set_aside: SetAside;
  prepared: Prepared;
  answer: CheckerAnswer;
}

export type Explain = ExplainGranted | ExplainRefusal;

export function isGranted(data: Explain): data is ExplainGranted {
  return data.access.granted === true;
}

// --- replay ------------------------------------------------------------------

export const CHANGE_KEYS = [
  "responsibility",
  "price",
  "approval",
  "delivery",
  "next_step",
  "reminder",
] as const;

export type ChangeKey = (typeof CHANGE_KEYS)[number];

export type ChangeLines = Partial<Record<ChangeKey, string[]>>;

export interface NewRecord {
  table: string;
  id: string;
  instant: string;
  clock: string;
  label: string;
  verdict: string | null;
  note: string | null;
}

export interface StillNeedsToAct {
  viewer: string;
  viewer_name: string | null;
  answer: boolean;
  reason: string;
}

export interface StopReminder {
  simulated: boolean;
  proposal: string;
  /** The proposal in words, for example "keep the reminder". */
  proposal_label?: string;
  ring: string | null;
  ledger: string | null;
  effect: string;
  visible: number;
  owner: string | null;
  owner_name: string | null;
  surface_now: boolean;
}

export interface ReplayStop {
  instant: string;
  clock: string;
  question: string;
  viewer: string;
  refused: boolean;
  viewer_name: string | null;
  task_title: string | null;
  groups: Record<string, Record<string, unknown> | null>;
  records_on_file?: number;
  new_records: NewRecord[];
  state: ChangeLines;
  changes: ChangeLines;
  changed: boolean;
  still_needs_to_act: StillNeedsToAct | null;
  reminder: StopReminder | null;
}

export interface ReminderSlot {
  org: string;
  task: string;
  owner: string | null;
  ring: string | null;
}

export interface ReminderLogEntry {
  org: string;
  task: string;
  proposal: string;
  effect: string;
  before: ReminderSlot | null;
  after: ReminderSlot | null;
}

export interface TwiceProof {
  question: string;
  instant: string;
  clock: string;
  refused: boolean;
  identical: boolean;
  served_from_memory: boolean;
  bytes: number;
  sha256: string;
  reminders_visible: number | null;
  reminder_effects: string[] | null;
  drafts_held: number | null;
}

export interface TwiceReport {
  simulated: boolean;
  requests: number;
  all_identical: boolean;
  at_most_one_reminder: boolean;
  reminder_log: ReminderLogEntry[];
  repeats_ignored: number;
  reminders_visible_at_end: number;
  drafts_held_at_end: number | null;
  drafts_sent: number;
  store_unchanged: boolean;
  proofs: TwiceProof[];
  passed: boolean;
}

export interface LiveEvent {
  sequence: number;
  table: string;
  id: string;
  instant: string;
  clock: string;
  label: string;
  first: string;
  replay: string;
  re_answered: number;
  answers_changed: number;
  re_answered_on_replay: number;
}

export interface OutOfOrder {
  order: string;
  matches_full_load: boolean;
  sha256: string;
  batched: boolean;
}

export interface Correction {
  table: string;
  id: string;
  instant: string;
  clock: string;
  label: string;
  field: string;
  was: string;
  now: string;
  corrected_at: string;
  first: string;
  replay: string;
  re_answered: number;
  answers_changed: number;
  re_answered_on_replay: number;
  answers_differing_from_uncorrected: number;
  matches_full_load: boolean;
  sha256: string;
  full_load_sha256: string;
  passed: boolean;
}

export interface LiveReport {
  simulated: boolean;
  available: boolean;
  starts_at: string | null;
  starts_clock: string | null;
  events: LiveEvent[];
  events_scope: string;
  deliveries: number | null;
  duplicates_ignored: number | null;
  re_answered_total: number | null;
  re_answered_on_replay_total: number | null;
  all_repeats_ignored: boolean | null;
  answers_compared: number | null;
  matches_full_load: boolean;
  sha256: string | null;
  full_load_sha256: string | null;
  out_of_order: OutOfOrder[];
  correction: Correction | null;
  batched: boolean;
  passed: boolean;
}

export interface ReplaySelection {
  org: string;
  task: string;
  viewer: string | null;
  requests: number;
  task_title: string | null;
  replayed: number;
  capped: boolean;
  starts_on: string | null;
}

export interface Replay {
  simulated: boolean;
  notice: string;
  selection: ReplaySelection;
  stops: ReplayStop[];
  twice?: TwiceReport;
  live?: LiveReport;
  ok: boolean;
  input: { files: number; sha256: string; unchanged: boolean };
}

// --- bench -------------------------------------------------------------------

export interface BenchTotal {
  runs: number;
  seconds_median: number;
  seconds_min: number;
  seconds_runs: number[];
  peak_mib: number;
}

export interface BenchChecker {
  measured: boolean;
  points: number;
  out_of: number;
  correct_groups: number;
  total_groups: number;
  passed: boolean;
  note: string;
}

export interface BenchApproach {
  approach: "baseline" | "entry" | string;
  label: string;
  command: string;
  total: BenchTotal;
  net_peak_mib: number;
  output_bytes: number;
  update_method: "full_rerun" | "incremental" | string;
  update_seconds: number;
  update_questions: number;
  update_records_reread: number;
  staff_update_seconds: number;
  staff_update_questions: number;
  checker: BenchChecker;
}

export interface BenchUpdate {
  table?: string;
  record_id: string;
  runs: number;
  microseconds_median: number;
  microseconds_min: number;
  questions_reanswered: number;
  questions_changed: number;
  questions_total: number;
  room_records?: number;
  org_rooms?: number;
  org_records?: number;
  dataset_records: number;
  matches_full_load: boolean;
}

export interface BenchDataset {
  folder: string;
  people: number;
  records: number;
  questions: number;
  approaches: BenchApproach[];
  outputs: {
    identical: boolean;
    byte_identical: boolean;
    questions_compared: number;
    differing_questions: string[];
  };
  update: BenchUpdate;
  update_staff: BenchUpdate;
  update_sample: {
    records: number;
    microseconds_median: number;
    microseconds_max: number;
    questions_reanswered_median: number;
    questions_reanswered_max: number;
    room_records_median: number;
    matches_full_load: boolean;
  };
  speedup_total: number;
  speedup_update: number;
  speedup_staff_update: number;
}

export interface Bench {
  environment: {
    label: string;
    platform: string;
    machine: string;
    cpu_count: number;
    memory_gib: number;
    python: string;
  };
  runs: number;
  method: Record<string, string>;
  interpreter_floor: { runs: number; seconds_median: number; peak_mib: number };
  datasets: BenchDataset[];
  guards_passed: boolean;
}

// --- overview ----------------------------------------------------------------

/** One question as listed on the overview, joined with the engine's replay. */
export interface QuestionListing {
  id: string;
  at: string;
  clock: string;
  text: string;
  viewer: string;
  viewerName: string | null;
  refused: boolean | null;
  followupState: string | null;
}

export interface TaskListing {
  task: string;
  title: string | null;
  questions: QuestionListing[];
  opening: boolean;
}
