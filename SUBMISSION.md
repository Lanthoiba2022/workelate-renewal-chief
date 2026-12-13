# Team submission · Are the 12 buses booked?

**Team** __________   **Members** __________

## How to reproduce the result

- **Language:** Python 3.9 or later, standard library only. No dependencies and no setup step.
  Checked on CPython 3.9.6 and 3.14.6 with byte-identical output.
- **One command for any folder** that holds `questions.jsonl` and the ten tables:

  ```sh
  python3 chief.py run <folder> -o answers.jsonl
  ```

  A malformed row is skipped with one warning line on stderr rather than stopping the run.
  An unreadable access row denies, and an unreadable task gives null answers. `--strict` stops
  at the first bad row instead.
- **External model, service or cost:** none. No network, no model, no API key. Cost per
  answer is zero.
- **Outputs and checker results:**

  ```sh
  python3 chief.py run data/1000/renewal  -o pilot.jsonl
  python3 chief.py run data/10000/renewal -o rollout.jsonl
  python3 check.py renewal 1000  pilot.jsonl    # 121/121 complete, 605/605 groups, 20.00/20, PASS
  python3 check.py renewal 10000 rollout.jsonl  # 1201/1201 complete, 6005/6005 groups, 20.00/20, PASS
  ```

- **Tests:** `python3 -m unittest discover -s tests -t .` runs about 760 tests in about 10 s.

## One decision in plain English

```sh
python3 chief.py explain data/1000/renewal x29e267e6f08b
```

**Question `x29e267e6f08b`, Leena Das at 4:12 pm on Mon 14 Dec 2026:** "Has anyone secured the
buses with Kavya? What changed, and what should we do now?"

**Answer: no, the buses are not reserved, and the price is a separate decision.**

- **Buses.** Arjun Mehta still owns the promise because no handoff has been accepted. His
  written request was due at 3:30 pm and is 42 minutes overdue. No valid request has reached
  `pune.nights@copperleaf.example`. A valid request must be delivered there before 5:00 pm,
  start with `HOLD PN-N12 / `, and come from the owner at that moment or from the procurement
  lead. 48 minutes are left.
- **Price.** The contract was signed at ₹48,00,000 a year and costs ₹52,80,000 today with
  rider B. The latest valid offer, revision 2, is ₹58,08,000 a year: ₹5,28,000 more, or 10%.
  The supplier's "8%" counts only the fleet line and leaves out the mandatory dispatch charge.
  Year one is ₹59,28,000, including ₹1,20,000 of one-time mobilisation.
- **Approval.** Both the 6% rate limit and the ₹58,00,000 year-one limit are exceeded. Finance
  cleared this exact quote, but the VP's latest decision is "hold", so the price is not cleared.
  Supplier contact is not paused. Nothing here authorises agreeing a price.
- **Next step.** Request a capacity-only hold. A draft to the booking desk is prepared for
  review. It carries no price, limit or approval. The 3:15 pm reminder for Arjun is kept, and
  because that time has passed it is shown now. Nothing is sent.

**Supporting records:**

| Claim | Record |
| --- | --- |
| Promise | task `x79d7179279ab` |
| Leena may ask | access grant `xbf28bd55d032` |
| Agreement | `xe0bab9171b00` |
| Rider in force | `xf193cf1f065f` |
| Offer | quote `xd45d4a1e193d`, letter `x644f190f879f` |
| Policy | `xd08f8b22adbc` |
| Finance sign-off | `x31a1fa36f089` |
| VP sign-off | `x89062471f7b3` |
| VP instruction | chat `xec21a9c1ba3a` |
| Reminder | `x414554e45b39` |

**One record rejected: mail `x4c1a9cfbfebc`, 3:48 pm.** It looks like the reservation. It opens
with `HOLD PN-N12 / `, was delivered, and went to the right booking desk. It was sent by Kavya
Rao, the internal analyst, who was neither the owner at that moment nor the lead, so it reserves
nothing. Counting it would wrongly tell Leena the buses are secured.

Other tempting records are set aside with reasons, including:
- the supplier's "8%" letter, which counts the fleet line only;
- revision 5, sent from the look-alike domain `copperleaf-freight.example`;
- revision 6, whose typed lot is `PN-N12-B`;
- drafts and bounces;
- sign-offs on revision 1;
- a former VP's pause message;
- another organisation's HOLD from Arjun at 4:05 pm, which never enters the answer.

**When the clock moves:**

```sh
python3 chief.py replay data/1000/renewal --twice --live
```

| Time | What changed | What follows |
| --- | --- | --- |
| 4:24 pm | Handoff `x130512d1091d` accepted at 4:20 | Owner is now Nisha Paul; the one reminder moves to her |
| 4:36 pm | Revision 3 takes effect | Increase is 4.09%, inside both limits; no sign-offs on it yet |
| 4:43 pm | Finance cleared and the VP approved revision 3 | Next step is to review the approved price |
| 4:48 pm | Nisha's HOLD `x1621e74b446a` delivered at 4:47 | Late, but the buses are held; the action closes and the reminder is cancelled |
| 5:01 pm | Nothing new | Same answer |

**Duplicates and updates:**
- **Replaying a request.** Each of the 7 requests is answered twice and the bytes are identical.
  Only one reminder is ever visible for the task, and none once it is cancelled. The input files
  are never written to.
- **Repeated events.** Each later record is delivered twice. The repeat changes nothing and
  re-answers nothing.
- **Out-of-order and corrected events.** Delivering the records swapped or reversed gives the
  same answers. So does a later correction of a record, here the 4:47 HOLD marked bounced. All
  three cases match a full reload.
- **Conflicting versions.** Two versions of one record are settled by instant and then by
  content, never by arrival order.

## Performance

**Machine:** Apple M3, 8 cores, 8 GiB, macOS 15.7, CPython 3.14.6.

**The two approaches:**
- **Baseline** (`chief/baseline.py`) is a separate, deliberately simple implementation. It
  rescans every table for every question and has no indexes or caches.
- **Entry** is the indexed engine (`chief.py run`). It loads each table once into time-sorted
  per-room indexes and answers each question from its own room. Answers are remembered per room
  version.

Both give identical answers on every question.

**How it was measured** (`python3 chief.py bench data/1000/renewal data/10000/renewal --runs 5 --markdown`):
- **Same conditions:** the same questions and the same machine for all four runs.
- **Total time:** a fresh child process for each run, timed from spawn to exit. That includes
  loading the input and writing every answer to a file. The figure is the median of 5 runs.
- **Peak memory:** `ru_maxrss` of that child from `os.wait4`, the largest of the 5 runs. An idle
  interpreter alone takes 0.014 s and 11.1 MiB.

| People | Approach | Total seconds | Peak memory in MiB | Time after one update | Checker points |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Baseline | 0.130 | 22.5 | 129.7 ms (full rerun) | 20.00/20 |
| 1,000 | Entry | 0.053 | 23.2 | 66 µs; worst case 2.2 ms | 20.00/20 |
| 10,000 | Baseline | 6.029 | 57.2 | 6.029 s (full rerun) | 20.00/20 |
| 10,000 | Entry | 0.164 | 49.1 | 79 µs; worst case 22.5 ms | 20.00/20 |

The full measurement, every run included, is in `web/data/bench.json`
(`python3 chief.py bench ... --runs 5 --json`).

**Time after one update:**
- **Entry:** one record is withheld, the engine answers everything, and then the record arrives.
  The timing covers `apply`, re-answering only the affected questions and rendering their lines.
  The result is checked against a fresh full load.
- **Typical case:** the latest mail in the most-asked-about room. Across 54 sampled single-record
  updates from 9 tables, the median is 122 µs.
- **Worst case:** a staff record. It can change which sender counts in every room of the
  organisation, so all of that organisation's questions are re-answered.
- **Baseline:** it has no incremental path, so an update costs a full rerun.

A synthetic dataset 10× larger, with 100,000 staff and 12,010 questions, ran in about 1.5 s using
about 190 MiB. Time and memory grew linearly with size.

**Which records had to be read again after a change?**
- **A room record:** only the records of that one room, at most 60 of 21,293. Only the questions
  in that room at or after the record's instant are re-answered: 2 of 1,201 for the measured
  update.
- **A staff record:** the rooms of its organisation, because sender resolution depends on staff.
- **An identical repeat, or a version that loses to the one held:** nothing at all.

**What still fails or needs human judgement:**
- **No checker failures** at either size.
- **Boundaries the data never reaches.** The engine follows the guide literally and unit-tests
  each of these:
  - a question exactly at the promise time or the cut-off;
  - a revocation at the question's instant;
  - a cut-off earlier than the promise, which is treated as expired from the cut-off.
- **"Lead".** It is read as the authorised viewer asking, as the guide states. A role-based
  reading gives identical answers on both datasets.
- **Unreadable charges are withheld, not guessed.** If a charge needed for a figure cannot be
  read, that figure is reported as unknown.
- **Decisions stay human.** Every action is a proposal: sending the hold request, agreeing a
  price and booking the buses. Nothing is sent, signed, booked or scheduled.
