import type { DatasetSize } from "./types";

/** The two shipped datasets. The client only ever names one of these. */
export const SIZES: readonly DatasetSize[] = ["1000", "10000"];

export const DEFAULT_SIZE: DatasetSize = "1000";

export const SIZE_LABELS: Record<DatasetSize, { short: string; long: string }> = {
  "1000": { short: "1,000", long: "1,000 pilot" },
  "10000": { short: "10,000", long: "10,000 rollout" },
};

/** Record, question and task ids: short, plain, and never a path. */
export const ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

export function parseSize(value: unknown): DatasetSize | null {
  return value === "1000" || value === "10000" ? value : null;
}

export function isValidId(value: unknown): value is string {
  return typeof value === "string" && ID_PATTERN.test(value);
}
