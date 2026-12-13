/**
 * Display formatting only. Nothing here decides or recomputes an answer:
 * every figure passed in comes straight from the engine's JSON.
 */

/** Indian digit grouping: 5808000 -> "58,08,000". */
export function groupIndian(value: number): string {
  const negative = value < 0;
  const digits = Math.trunc(Math.abs(value)).toString();
  let grouped = digits;
  if (digits.length > 3) {
    const head = digits.slice(0, -3);
    const tail = digits.slice(-3);
    grouped = `${head.replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${tail}`;
  }
  return negative ? `-${grouped}` : grouped;
}

/** Rupees with Indian grouping: 5808000 -> "₹58,08,000". */
export function inr(value: number): string {
  return value < 0 ? `-₹${groupIndian(-value)}` : `₹${groupIndian(value)}`;
}

/** A count of minutes as words: 48 -> "48 min", 125 -> "2 h 5 min". */
export function minutesText(minutes: number): string {
  const total = Math.abs(minutes);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

const IST_OFFSET_MS = 330 * 60 * 1000;

/**
 * An ISO instant with offset shown as India clock time, e.g. "4:12 pm".
 * Done with fixed arithmetic so the server's own time zone never matters.
 */
export function istClock(iso: string | null | undefined): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return iso;
  const local = new Date(ms + IST_OFFSET_MS);
  const hours24 = local.getUTCHours();
  const minutes = local.getUTCMinutes().toString().padStart(2, "0");
  const suffix = hours24 >= 12 ? "pm" : "am";
  const hours12 = hours24 % 12 === 0 ? 12 : hours24 % 12;
  return `${hours12}:${minutes} ${suffix}`;
}

/** Sort key for ISO instants with offsets. */
export function instantMs(iso: string): number {
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? Number.POSITIVE_INFINITY : ms;
}

/** Seconds as the bench reports them, e.g. 0.052991 -> "0.053 s". */
export function seconds(value: number): string {
  return `${value.toFixed(3)} s`;
}

/** Microseconds in the most readable unit: 70.04 -> "70 µs", 2305.8 -> "2.3 ms". */
export function microseconds(value: number): string {
  if (value < 1000) return `${Math.round(value)} µs`;
  if (value < 1_000_000) return `${(value / 1000).toFixed(1)} ms`;
  return `${(value / 1_000_000).toFixed(3)} s`;
}

export function mib(value: number): string {
  return `${value.toFixed(1)} MiB`;
}

export function thousands(value: number): string {
  return value.toLocaleString("en-US");
}

/** Readable labels for engine codes. Unknown codes are shown as they are. */
export const TABLE_LABELS: Record<string, string> = {
  tasks: "Task",
  access: "Access grant",
  documents: "Document",
  mail: "Mail",
  policy: "Policy",
  signoffs: "Sign-off",
  chat: "Chat",
  reminders: "Reminder",
  handoffs: "Handoff",
  staff: "Staff",
  checks: "Check",
};

export const SECTION_LABELS: Record<string, string> = {
  followup: "Follow-up",
  access: "Access",
  agreement: "Agreement",
  price: "Price",
  approval: "Approval",
  next: "Next step",
};

export const PROMISE_STATE_LABELS: Record<string, string> = {
  open: "Open",
  overdue: "Overdue",
  late: "Kept late",
  kept: "Kept",
  expired: "Window missed",
};

export const CHANGE_LABELS: Record<string, string> = {
  responsibility: "Responsibility",
  price: "Price",
  approval: "Approval",
  delivery: "Delivery",
  next_step: "Next step",
  reminder: "Reminder",
};

export function label(map: Record<string, string>, code: string | null | undefined): string {
  if (!code) return "";
  return map[code] ?? code;
}

/** A lower-case engine phrase as the start of a sentence: display only. */
export function sentence(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}
