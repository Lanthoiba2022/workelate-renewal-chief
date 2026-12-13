import "server-only";

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

/**
 * The single doorway to the Python command line.
 *
 * - `execFile`, never a shell: arguments are passed as a fixed array and are
 *   never interpreted, so no input can become a command.
 * - Callers only ever pass a fixed sub-command, a folder chosen from a fixed
 *   map and ids that were validated against the loaded questions file.
 * - A timeout, an output cap and a small concurrency limit bound the cost.
 * - Failures surface as one plain message; the command line, stderr and
 *   stack traces stay on the server.
 */

const TIMEOUT_MS = 20_000;
const MAX_BUFFER = 16 * 1024 * 1024;
const MAX_CONCURRENT = 4;

export class ChiefError extends Error {
  /** Safe to show to a reader. */
  readonly publicMessage: string;

  constructor(publicMessage: string) {
    super(publicMessage);
    this.name = "ChiefError";
    this.publicMessage = publicMessage;
  }
}

/** The repository root that holds `chief.py`; the web app lives in `web/`. */
export function repoRoot(): string {
  const fromEnv = process.env.CHIEF_ROOT;
  const root = fromEnv ? path.resolve(fromEnv) : path.resolve(process.cwd(), "..");
  return root;
}

function pythonExecutable(): string {
  // Server-side setting only; the client can never choose it.
  return process.env.CHIEF_PYTHON || "python3";
}

let running = 0;
const waiting: Array<() => void> = [];

async function acquire(): Promise<void> {
  if (running < MAX_CONCURRENT) {
    running += 1;
    return;
  }
  await new Promise<void>((resolve) => waiting.push(resolve));
  running += 1;
}

function release(): void {
  running -= 1;
  const next = waiting.shift();
  if (next) next();
}

/**
 * Run `python3 -B chief.py <args...>` from the repository root and return
 * stdout. `-B` keeps the run from writing bytecode into the repository.
 */
export async function runChief(args: readonly string[]): Promise<string> {
  const root = repoRoot();
  if (!existsSync(/*turbopackIgnore: true*/ path.join(root, "chief.py"))) {
    throw new ChiefError("The Chief engine was not found next to the web app.");
  }
  await acquire();
  try {
    return await new Promise<string>((resolve, reject) => {
      execFile(
        /*turbopackIgnore: true*/ pythonExecutable(),
        ["-B", "chief.py", ...args],
        {
          cwd: root,
          timeout: TIMEOUT_MS,
          maxBuffer: MAX_BUFFER,
          windowsHide: true,
          encoding: "utf8",
          // A minimal environment: nothing from the web server leaks into the engine.
          env: {
            NODE_ENV: process.env.NODE_ENV,
            PATH: process.env.PATH ?? "/usr/bin:/bin",
            PYTHONIOENCODING: "utf-8",
            PYTHONUTF8: "1",
          },
        },
        (error, stdout) => {
          if (error) {
            const timedOut = error.killed === true || error.signal === "SIGTERM";
            // Log a short line for the operator; never the stack or the command.
            console.warn(`chief: ${args[0] ?? "command"} failed${timedOut ? " (timed out)" : ""}`);
            reject(
              new ChiefError(
                timedOut
                  ? "The engine took too long to answer. Please try again."
                  : "The engine could not produce this answer.",
              ),
            );
            return;
          }
          resolve(stdout);
        },
      );
    });
  } finally {
    release();
  }
}

/** Run the command line and parse its JSON output. */
export async function runChiefJson<T>(args: readonly string[]): Promise<T> {
  const stdout = await runChief(args);
  try {
    return JSON.parse(stdout) as T;
  } catch {
    throw new ChiefError("The engine returned output that could not be read.");
  }
}
