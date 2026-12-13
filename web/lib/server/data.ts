import "server-only";

import { readFile, readdir, stat } from "node:fs/promises";
import path from "node:path";

import { instantMs, istClock } from "@/lib/format";
import { isValidId } from "@/lib/sizes";
import type {
  DatasetSize,
  Explain,
  QuestionRow,
  Replay,
  TaskListing,
} from "@/lib/types";

import { ChiefError, repoRoot, runChiefJson } from "./python";

/**
 * Data access for the pages. Answers are deterministic for unchanged input
 * files, so each result is kept in memory, keyed by dataset size and id. The
 * cache for a size is dropped as soon as any of its input files changes.
 */

/** The only folders the app ever passes to the engine. */
const FOLDERS: Record<DatasetSize, string> = {
  "1000": "data/1000/renewal",
  "10000": "data/10000/renewal",
};

const SIGNATURE_TTL_MS = 2_000;

interface QuestionIndex {
  rows: QuestionRow[];
  byId: Map<string, QuestionRow>;
  byTask: Map<string, QuestionRow[]>;
}

interface SizeState {
  signature: string;
  checkedAt: number;
  questions: Promise<QuestionIndex> | null;
  results: Map<string, Promise<unknown>>;
}

const states = new Map<DatasetSize, SizeState>();

// The data lives outside the web app, in the repository; the bundler is told
// not to trace these runtime paths into the build output.
function folderPath(size: DatasetSize): string {
  return path.join(/*turbopackIgnore: true*/ repoRoot(), FOLDERS[size]);
}

/** Sizes and modification times of the input files, as one string. */
async function inputSignature(size: DatasetSize): Promise<string> {
  const folder = folderPath(size);
  try {
    const names = (await readdir(/*turbopackIgnore: true*/ folder)).filter((name) => name.endsWith(".jsonl")).sort();
    const parts = await Promise.all(
      names.map(async (name) => {
        const info = await stat(/*turbopackIgnore: true*/ path.join(/*turbopackIgnore: true*/ folder, name));
        return `${name}:${info.size}:${info.mtimeMs}`;
      }),
    );
    return parts.join("|");
  } catch {
    throw new ChiefError("The dataset folder could not be read.");
  }
}

async function state(size: DatasetSize): Promise<SizeState> {
  const now = Date.now();
  let current = states.get(size);
  if (current && now - current.checkedAt < SIGNATURE_TTL_MS) return current;
  const signature = await inputSignature(size);
  current = states.get(size);
  if (!current || current.signature !== signature) {
    current = { signature, checkedAt: now, questions: null, results: new Map() };
    states.set(size, current);
  } else {
    current.checkedAt = now;
  }
  return current;
}

/** Remember one result per key; a failure is not remembered. */
async function remember<T>(size: DatasetSize, key: string, load: () => Promise<T>): Promise<T> {
  const current = await state(size);
  const found = current.results.get(key);
  if (found) return found as Promise<T>;
  const pending = load();
  current.results.set(key, pending);
  pending.catch(() => {
    if (current.results.get(key) === pending) current.results.delete(key);
  });
  return pending;
}

function isQuestionRow(value: unknown): value is QuestionRow {
  if (typeof value !== "object" || value === null) return false;
  const row = value as Record<string, unknown>;
  return (
    isValidId(row.id) &&
    isValidId(row.task) &&
    typeof row.org === "string" &&
    typeof row.viewer === "string" &&
    typeof row.at === "string" &&
    typeof row.text === "string"
  );
}

async function readQuestions(size: DatasetSize): Promise<QuestionIndex> {
  let raw: string;
  try {
    raw = await readFile(/*turbopackIgnore: true*/ path.join(folderPath(size), "questions.jsonl"), "utf8");
  } catch {
    throw new ChiefError("The questions file could not be read.");
  }
  const rows: QuestionRow[] = [];
  for (const line of raw.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (isQuestionRow(parsed)) rows.push(parsed);
    } catch {
      // A malformed row is skipped here, as the engine skips it too.
    }
  }
  const byId = new Map<string, QuestionRow>();
  const byTask = new Map<string, QuestionRow[]>();
  for (const row of rows) {
    if (!byId.has(row.id)) byId.set(row.id, row);
    const list = byTask.get(row.task);
    if (list) list.push(row);
    else byTask.set(row.task, [row]);
  }
  for (const list of byTask.values()) {
    list.sort((a, b) => instantMs(a.at) - instantMs(b.at));
  }
  return { rows, byId, byTask };
}

export async function getQuestions(size: DatasetSize): Promise<QuestionIndex> {
  const current = await state(size);
  if (!current.questions) {
    const pending = readQuestions(size);
    current.questions = pending;
    pending.catch(() => {
      if (current.questions === pending) current.questions = null;
    });
  }
  return current.questions;
}

/** A question id the client sent, accepted only if it is in the file. */
export async function knownQuestion(size: DatasetSize, id: string): Promise<QuestionRow | null> {
  if (!isValidId(id)) return null;
  const { byId } = await getQuestions(size);
  return byId.get(id) ?? null;
}

/** A task id the client sent, accepted only if some question names it. */
export async function knownTask(size: DatasetSize, task: string): Promise<boolean> {
  if (!isValidId(task)) return false;
  const { byTask } = await getQuestions(size);
  return byTask.has(task);
}

/** `chief explain <folder> <id> --json`, for a question known to exist. */
export async function getExplain(size: DatasetSize, id: string): Promise<Explain | null> {
  const question = await knownQuestion(size, id);
  if (!question) return null;
  return remember(size, `explain:${question.id}`, () =>
    runChiefJson<Explain>(["explain", FOLDERS[size], question.id, "--json"]),
  );
}

/** `chief replay <folder> --task <id> --twice --live --json`. */
export async function getReplay(size: DatasetSize, task: string): Promise<Replay | null> {
  if (!(await knownTask(size, task))) return null;
  return remember(size, `replay:${task}`, () =>
    runChiefJson<Replay>(["replay", FOLDERS[size], "--task", task, "--twice", "--live", "--json"]),
  );
}

/** The plain clock walk of one task, used for names and states on the overview. */
async function getReplayLight(size: DatasetSize, task: string): Promise<Replay | null> {
  if (!(await knownTask(size, task))) return null;
  return remember(size, `replay-light:${task}`, () =>
    runChiefJson<Replay>(["replay", FOLDERS[size], "--task", task, "--json"]),
  );
}

export interface OpeningCase {
  task: string;
  question: string | null;
}

/**
 * The opening case is the engine's own default replay: the most asked-about
 * task. Its first question with access is where a reader should start.
 */
export async function getOpeningCase(size: DatasetSize): Promise<OpeningCase> {
  const replay = await remember(size, "replay-default", () =>
    runChiefJson<Replay>(["replay", FOLDERS[size], "--json"]),
  );
  const first = replay.stops.find((stop) => !stop.refused) ?? replay.stops[0];
  return { task: replay.selection.task, question: first?.question ?? null };
}

export interface TaskPage {
  tasks: TaskListing[];
  totalTasks: number;
  totalQuestions: number;
  matchingTasks: number;
  page: number;
  pages: number;
  opening: OpeningCase;
}

export const TASKS_PER_PAGE = 20;

/** One task's questions from the file, joined with the engine's clock walk. */
async function buildListing(size: DatasetSize, task: string, openingTask: string): Promise<TaskListing> {
  const { byTask } = await getQuestions(size);
  const questions = byTask.get(task) ?? [];
  let replay: Replay | null = null;
  try {
    replay = await getReplayLight(size, task);
  } catch {
    replay = null; // Names are a convenience; the list still renders without them.
  }
  const stops = new Map((replay?.stops ?? []).map((stop) => [stop.question, stop]));
  return {
    task,
    title: replay?.selection.task_title ?? null,
    opening: task === openingTask,
    questions: questions.map((row) => {
      const stop = stops.get(row.id);
      const followup = stop?.groups?.followup;
      const followupState = followup && typeof followup.state === "string" ? followup.state : null;
      return {
        id: row.id,
        at: row.at,
        clock: stop?.clock ?? istClock(row.at),
        text: row.text,
        viewer: row.viewer,
        viewerName: stop?.viewer_name ?? null,
        refused: stop ? stop.refused : null,
        followupState,
      };
    }),
  };
}

/** The opening case's listing, for the "Start here" card. */
export async function getOpeningListing(size: DatasetSize): Promise<TaskListing | null> {
  const opening = await getOpeningCase(size);
  if (!(await knownTask(size, opening.task))) return null;
  return buildListing(size, opening.task, opening.task);
}

/**
 * Tasks for the overview: the opening case first, then by earliest question.
 * `query` filters by task id or question id (substring, case-insensitive).
 */
export async function getTaskPage(size: DatasetSize, query: string, page: number): Promise<TaskPage> {
  const { rows, byTask } = await getQuestions(size);
  const opening = await getOpeningCase(size);
  const needle = query.trim().toLowerCase();

  const order = [...byTask.keys()].sort((a, b) => {
    if (a === opening.task) return -1;
    if (b === opening.task) return 1;
    const first = instantMs(byTask.get(a)?.[0]?.at ?? "") - instantMs(byTask.get(b)?.[0]?.at ?? "");
    return first !== 0 ? first : a.localeCompare(b);
  });

  const matching = needle
    ? order.filter(
        (task) =>
          task.toLowerCase().includes(needle) ||
          (byTask.get(task) ?? []).some((row) => row.id.toLowerCase().includes(needle)),
      )
    : order;

  const pages = Math.max(1, Math.ceil(matching.length / TASKS_PER_PAGE));
  const current = Math.min(Math.max(1, page), pages);
  const slice = matching.slice((current - 1) * TASKS_PER_PAGE, current * TASKS_PER_PAGE);

  const tasks = await Promise.all(slice.map((task) => buildListing(size, task, opening.task)));

  return {
    tasks,
    totalTasks: byTask.size,
    totalQuestions: rows.length,
    matchingTasks: matching.length,
    page: current,
    pages,
    opening,
  };
}

export { ChiefError };
