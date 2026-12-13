# Chief · web view

A read-only web view over the Chief command line. Every answer, replay and figure on these
pages is printed by `chief.py` and shown as it is; the web app never computes or changes an
answer. Nothing is sent, booked, signed or scheduled.

## Prerequisites

- Node.js 20.9 or later (npm included)
- Python 3.9 or later on `PATH` as `python3` (standard library only, as for the engine)

## Run it

```sh
cd web && npm install && npm run dev
```

Then open http://localhost:3000. For a production build:

```sh
npm run build && npm run start      # serves on http://localhost:3000
```

| Script | What it does |
| --- | --- |
| `npm run dev` | Development server |
| `npm run build` | Production build |
| `npm run start` | Serve the production build |
| `npm run lint` | ESLint (Next.js core-web-vitals and TypeScript rules) |
| `npm run typecheck` | Generates route types, then `tsc --noEmit` (strict) |

## Pages

| Path | Shows |
| --- | --- |
| `/1000`, `/10000` | The story, the dataset switch and every renewal task with its questions; the opening case is marked "Start here". Filter by task or question id; 20 tasks per page. |
| `/<size>/q/<question id>` | One answer: verdict, buses and price as separate decisions, who acts now, evidence, evidence set aside, drafts for review and the raw checker answer. A viewer without access sees only the refusal. |
| `/<size>/replay/<task id>` | The clock walk of one renewal, stop by stop, with the replay, live-feed, out-of-order, correction and input-file proofs. `/<size>/replay` opens the most asked-about task. |
| `/performance` | The measured benchmark snapshot in `data/bench.json`. |
| `/api/explain?size=&id=`, `/api/replay?size=&task=` | The engine's JSON, unchanged. |

## How it calls the Python command line

All engine access is in `lib/server/python.ts` and `lib/server/data.ts`, which run only on the
server.

- `node:child_process.execFile` (never a shell) runs `python3 -B chief.py <sub-command> ...`
  with a fixed argument list, `cwd` set to the repository root (the parent of `web/`), a 20 s
  timeout, a 16 MiB output cap, a minimal environment and at most four engine processes at once.
- The commands used are `explain <folder> <id> --json`, `replay <folder> --task <id> --twice
  --live --json` and `replay <folder> [--task <id>] --json`. The question list is read directly
  from `data/<size>/renewal/questions.jsonl`.
- Results are cached in memory by dataset size and id. Answers are deterministic for unchanged
  input, so the cache for a size is dropped as soon as any of its input files changes size or
  modification time.
- The benchmark is never run by the app. `data/bench.json` is a snapshot of
  `python3 chief.py bench data/1000/renewal data/10000/renewal --runs 5 --json --quiet`, taken
  once from the repository root; the Performance page labels it with its measurement environment.
- Optional server-side settings: `CHIEF_ROOT` (repository root) and `CHIEF_PYTHON` (interpreter).
  The browser can set neither.

## Security notes

- **Inputs.** The size must be exactly `1000` or `10000` and maps to a fixed folder; a path is
  never accepted from the client. Question and task ids must match `^[A-Za-z0-9_-]{1,64}$` and
  must appear in the loaded questions file before the engine is called. Invalid input is a 404
  on pages (checked in route layouts, before any streaming) and a 400 or 404 JSON error from
  the API, and nothing is executed.
- **Errors.** The engine's stderr, the command line and stack traces stay on the server; the
  reader sees a fixed message.
- **Output.** Record text is rendered as React text, which escapes it. There is no
  `dangerouslySetInnerHTML` anywhere.
- **Headers.** Every page gets a per-request nonce and a Content-Security-Policy without
  `unsafe-eval` or `unsafe-inline` in production (`proxy.ts`), plus `frame-ancestors 'none'`,
  `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  a restrictive `Permissions-Policy` and `Cross-Origin-Opener-Policy` (`next.config.ts`). Bars are
  drawn with SVG attributes so no inline style is needed.
- **Offline.** System font stacks only; no web fonts, CDNs, analytics or other network calls at
  runtime.
