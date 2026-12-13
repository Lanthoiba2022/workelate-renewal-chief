import "server-only";

import snapshot from "@/data/bench.json";
import type { Bench } from "@/lib/types";

/**
 * The measured snapshot from `chief.py bench ... --json`, taken once and kept
 * in `web/data/bench.json`. The web app never runs the benchmark itself.
 */
export function getBench(): Bench {
  return snapshot as unknown as Bench;
}
