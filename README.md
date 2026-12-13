# Chief · Are the 12 buses booked?

An offline assistant for the WorkElate renewal challenge. For each question it reads
only the records that person could see at that moment, then answers five things:
which agreement applies, what the real price increase is, who approved which version,
whether the promised follow-up actually happened, and what to do next.

It keeps two questions apart on purpose: **what can be done about the buses** and
**what may be agreed on price**.

- Python 3.9 or later, standard library only. No packages, no network, no model, no API key.
- Every answer is a pure function of the records. The same input always gives the same bytes.
- Nothing is ever sent, booked, signed or scheduled. Reminders and drafts are simulated.

## Run it

```sh
python3 chief.py run data/1000/renewal  > pilot.jsonl
python3 chief.py run data/10000/renewal > rollout.jsonl
python3 check.py renewal 1000  pilot.jsonl
python3 check.py renewal 10000 rollout.jsonl
```

`run` accepts any folder that holds the eleven `.jsonl` input files, so a fresh or
changed case needs no code change. A malformed row is skipped with one warning line
(an unreadable access row denies, an unreadable task gives null answers); `--strict`
stops at the first bad row instead:

```sh
python3 chief.py run /path/to/another/folder > answers.jsonl
```

## Commands

| Command | What it does |
| --- | --- |
| `run <folder>` | Answers every question, one JSON line each |
| `explain <folder> <question-id>` | One answer in plain English: the record behind each claim, the evidence set aside and why, an internal reminder and a supplier draft for review |
| `replay <folder> [--task ID] [--twice] [--live]` | Advances the clock through one renewal and shows each change of responsibility, price or delivery. `--twice` replays every request; `--live` feeds later records as events, each delivered twice and out of order |
| `bench <folder>...` | Full-run time, peak memory and the cost of one live update, against the baseline |
| `inspect <folder>` | Record counts per table |

`explain` and `replay` take `--json` for the same content as data.

```sh
python3 chief.py explain data/1000/renewal x29e267e6f08b
python3 chief.py replay  data/1000/renewal --twice --live
python3 chief.py bench   data/1000/renewal data/10000/renewal --markdown
```

## Web view

`web/` is a read-only Next.js view over the same commands: each question with its
evidence, the clock replay with its proofs, and the measured performance. It shows the
engine's JSON as it is and computes no answer of its own. See `web/README.md`
(`cd web && npm install && npm run dev`, then open http://localhost:3000).

## How it works

| Module | Role |
| --- | --- |
| `chief/store.py`, `records.py` | Streams the files into compact typed records. Every timestamp becomes one UTC instant; each room keeps its records sorted by instant. Ingest is idempotent on (table, organisation, id). |
| `chief/rules.py`, `terms.py` | The access gate and the five decisions as pure functions over a snapshot of one room at one instant. Money and rates use integers and exact fractions, never floats. |
| `chief/evidence.py`, `trace.py` | Optional evidence trail: each record used, and each tempting record rejected with its reason. |
| `chief/engine.py` | Answers questions, remembers them per room version, and re-answers only the affected room after a live change. |
| `chief/explain.py`, `explaining/`, `drafts.py` | The plain-English answer and the prepared next step. A guard refuses any supplier draft that carries an internal figure, limit, approval or name. |
| `chief/replay.py`, `replaying/`, `simulator.py` | The clock walk and the simulated reminder book: at most one visible reminder per organisation and task, however often a request is replayed. |
| `chief/bench.py`, `benchmark/` | Cold full runs in fresh processes, peak memory per process, and the cost of one live update, against the baseline. |
| `chief/wording.py`, `textsafe.py` | Shared reader-facing labels, money and time formats, and the sanitiser every record-derived string passes through. |
| `chief/baseline.py` | A separate, deliberately simple implementation with no indexes. It is the performance baseline and an independent cross-check: both must agree on every question. |

### What keeps answers safe

- **Time.** Stamps are compared as instants, never as text, because the data mixes India time and UTC. A record is visible at its own instant; end times, revocations and the cut-off are exclusive.
- **Scope.** A question sees one organisation and one room. Another organisation that reuses the same room ids can never leak in.
- **Access.** Without a current grant all five groups are null and nothing about the task is revealed.
- **Typed fields over prose.** Titles, subjects, names and quoted replies prove nothing; only record fields and the signed agreement's clauses count.
- **Replays and duplicates.** A repeated request returns the identical answer. A repeated event changes nothing. Events delivered out of order converge on the same answers as a full load, and conflicting versions of one record are settled by instant then content, never by arrival.
- **Inputs are never written.** `run -o` refuses any path inside the data folder and writes through a temporary file.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

The suite reproduces the checker result for both sizes, pins the boundaries the shipped
data never reaches, compares the engine with the baseline on synthetic rooms, and
proves that applying a record equals reloading everything.

## Repository

`data/` and `check.py` are the organisers' fictional dataset and checker, unmodified.
`pilot.jsonl` and `rollout.jsonl` are this entry's answers. `SUBMISSION.md` holds the
reproduction steps, one decision in plain English and the measured performance.
