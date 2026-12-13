> **Solution walkthrough (slides):** [Chief presentation](https://docs.google.com/presentation/d/1sa4wE-vYprecxIgDVw0xanEHI_iD8YfC6icBgBAmoHM/edit?usp=sharing) 

> **Demo Video:** https://youtu.be/jSY9sN0mFlg

# Chief · Are the 12 buses booked?

An offline decision tool for the WorkElate renewal challenge. For each question it reads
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

## Architecture

One engine sits behind every command. The command line, the checker and the web view
only read what it prints.

```mermaid
flowchart LR
    subgraph inputs["Input folder · 11 JSONL files"]
        files["tasks · access · documents · mail<br/>policy · signoffs · chat · reminders<br/>handoffs · staff · questions"]
    end

    subgraph core["chief/ · Python standard library"]
        store["Store<br/>typed records, UTC instants,<br/>per-room timelines"]
        engine["Engine<br/>answers remembered<br/>per room version"]
        rules["Rules<br/>access gate + five decisions"]
        baseline["Baseline<br/>no indexes, independent<br/>cross-check"]
    end

    subgraph commands["chief.py commands"]
        run["run"]
        explain["explain<br/>evidence + drafts"]
        replay["replay<br/>clock walk + reminder book"]
        bench["bench"]
    end

    files --> store --> engine --> rules
    engine --> run & explain & replay
    bench --> engine & baseline
    run --> out["pilot.jsonl / rollout.jsonl"] --> checker["check.py"]

    subgraph web["web/ · Next.js, read only"]
        pages["Questions · Replay · Performance"]
    end
    pages -- "execFile, fixed arguments,<br/>timeout and output cap" --> explain & replay
```

### Answering one question

Every question runs through the same pipeline. Only records of the question's own
organisation and room, at or before its instant, are visible.

```mermaid
flowchart TD
    q["Question<br/>org · viewer · task · instant"] --> memo{"Same room version<br/>answered before?"}
    memo -- yes --> copy["Return a fresh copy<br/>of the remembered answer"]
    memo -- no --> gate{"Access gate<br/>current grant for the room?"}
    gate -- no --> nulls["All five groups null<br/>nothing about the task revealed"]
    gate -- yes --> snap["Snapshot: one room,<br/>records at or before the instant"]
    snap --> agreement["1 · Agreement<br/>signed source + riders in effect"]
    agreement --> price["2 · Price<br/>valid quote on the same lot,<br/>real increase in basis points"]
    price --> approval["3 · Approval<br/>policy limits, sign-offs on the exact quote,<br/>VP pause instruction"]
    agreement --> followup["4 · Follow-up<br/>owner at the time, valid HOLD receipt,<br/>kept / late / open / overdue / expired"]
    approval & followup --> step["5 · Next step<br/>closed › escalate › pause › review › request hold<br/>+ one reminder decision"]
    step --> line["One JSON line<br/>same input, same bytes"]
    nulls --> line
    copy --> line
```

### Live updates

A new or repeated record never triggers a full reload. It moves the version of the room it
touches (or of the organisation, for a staff record), and only the questions in that scope,
asked at or after the change, are answered again.

```mermaid
sequenceDiagram
    participant Feed as Event feed
    participant Engine
    participant Store
    participant Rules

    Feed->>Engine: apply(table, record)
    Engine->>Store: ingest by (table, organisation, id)
    alt duplicate or older version
        Store-->>Engine: unchanged, version kept
    else new or later version
        Store-->>Engine: added / replaced, version + 1
        Engine->>Engine: affected = same organisation, that room<br/>(every room for a staff record), asked at or after the change
        loop each affected question
            Engine->>Rules: decide on a fresh snapshot
            Rules-->>Engine: five groups
        end
    end
    Engine-->>Feed: answers equal to a full reload
```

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
