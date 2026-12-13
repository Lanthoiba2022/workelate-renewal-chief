"""The replay report as text for a terminal.

Every value printed here is cleaned again on the way out, so a report built
by hand cannot carry control characters to the screen either. Verdicts come
from the ``passed`` flags the proofs computed; nothing is re-judged here.
"""

from __future__ import annotations

import re
import textwrap
from types import MappingProxyType
from typing import Any, List, Mapping, Optional

from chief.replaying.common import AREAS, DIGEST_LENGTH, LABEL_LIMIT, LINE_LIMIT, REQUEST_LIMIT
from chief import textsafe
from chief.replaying.live import BATCHED_NOTICE, CORRECTION_LAG_SECONDS
from chief.simulator import clean
from chief.trace import USED
from chief.wording import TABLE_NOUNS, plural, record_ref

__all__ = ["render"]

_WIDTH = 100
# Never wrap narrower than this, however deep the indent: a word per line helps nobody.
_MIN_WRAP = 20
_MAX_LISTED = 12
_MAX_EVENTS = 24
_NOUN_WIDTH = max(len(noun) for noun in TABLE_NOUNS.values())
_BOLD, _DIM, _RED, _GREEN, _YELLOW, _CYAN = "1", "2", "31", "32", "33", "36"
_AREA_TITLES: Mapping[str, str] = MappingProxyType(
    {
        "responsibility": "Responsibility",
        "price": "Price",
        "approval": "Approval",
        "delivery": "Delivery",
        "next_step": "Next step",
        "reminder": "Reminder",
    }
)
_PAD = max(len(title) for title in _AREA_TITLES.values()) + 2
# One bounded class and a literal: linear time.
_CLOCK_GAP = re.compile(r"([0-9]) (am|pm)\b")


class _Paint:
    """Wraps text in a colour only when colour is wanted."""

    __slots__ = ("enabled",)

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text


def _safe(value: Any) -> str:
    """Identifiers and names are data too: clean them before they are printed."""
    return clean(value, LABEL_LIMIT)


def _safe_long(value: Any) -> str:
    return clean(value, LINE_LIMIT)


def _noun(table: Any) -> str:
    return _safe(TABLE_NOUNS.get(table, table))


def _verdict(passed: bool, paint: _Paint) -> str:
    return paint(_GREEN, "OK") if passed else paint(_RED, "FAILED")


def _wrap(text: str, width: int) -> List[str]:
    """Wrap ``text`` without parting a clock time from its am or pm."""
    glued = _CLOCK_GAP.sub("\\1\u00a0\\2", text)
    parts = textwrap.wrap(glued, max(_MIN_WRAP, width), break_on_hyphens=False)
    return [part.replace("\u00a0", " ") for part in parts] or [""]


def _block(lead: str, text: str, indent: int, shown: Optional[str] = None) -> List[str]:
    """Wrap ``text`` after ``lead``, aligning continuation lines under the text.

    ``shown`` replaces the lead in the output while the lead keeps deciding
    the widths, so a coloured or blanked lead does not disturb the layout.
    """
    parts = _wrap(text, _WIDTH - indent - len(lead))
    pad = " " * indent
    first = pad + (lead if shown is None else shown) + parts[0]
    return [first] + [pad + " " * len(lead) + part for part in parts[1:]]


def _para(text: str) -> List[str]:
    return _block("", text, 4)


# --- one stop --------------------------------------------------------------


def _area_lines(areas: Mapping[str, List[str]], paint: _Paint) -> List[str]:
    lines: List[str] = []
    for area in AREAS:
        lead = f"{_AREA_TITLES[area]:<{_PAD}}"
        for position, text in enumerate(areas.get(area, ())):
            shown = " " * len(lead) if position else paint(_CYAN, lead)
            tag = " [simulated]" if area == "reminder" else ""
            lines.extend(_block(lead, _safe_long(text) + tag, 4, shown))
    return lines


def _record_lines(records: List[Mapping[str, Any]], paint: _Paint) -> List[str]:
    if not records:
        return ["    No new records in this room."]
    lines = [f"    New in this room: {plural(len(records), 'record')}"]
    for record in records[:_MAX_LISTED]:
        noun = f"{_noun(record['table']):<{_NOUN_WIDTH}}"
        lead = f"{_safe(record['clock']):>8}  {noun} {_safe(record['id'])}  "
        lines.extend(_block(lead, _safe(record["label"]), 6))
        if record["verdict"] is not None:
            word = "used" if record["verdict"] == USED else "set aside"
            note = _block("-> ", f"{word}: {_safe(record['note'])}", 6 + len(lead))
            lines.extend(paint(_DIM, line) for line in note)
    if len(records) > _MAX_LISTED:
        more = plural(len(records) - _MAX_LISTED, "more record")
        lines.append(f"      ... and {more} (all are listed with --json)")
    return lines


def _act_lines(needs: Mapping[str, Any], paint: _Paint) -> List[str]:
    word = paint(_YELLOW, "YES") if needs["answer"] else paint(_GREEN, "NO")
    question = f"Does {_safe(needs['viewer_name'])} still need to act?"
    return [f"    {paint(_BOLD, question)} {word}"] + _block("", _safe_long(needs["reason"]), 6)


def _proof_line(proof: Mapping[str, Any], paint: _Paint) -> str:
    """The one-line proof for a stop; kept on one line so it can be grepped."""
    lead = f"    Replay: {_verdict(proof['identical'], paint)} - "
    if not proof["identical"]:
        return lead + "the answers differ"
    if proof["refused"]:
        return lead + "the second answer is the same refusal; nothing is shown"
    first, second = proof["reminder_effects"]
    drafts = "" if proof["drafts_held"] is None else f"; drafts held {proof['drafts_held']}, sent 0"
    return (
        f"{lead}same {proof['bytes']} bytes (sha256 {_safe(proof['sha256'])}); "
        f"reminders visible: {proof['reminders_visible']} ({first}, then {second}){drafts}"
    )


def _granted_lines(stop: Mapping[str, Any], paint: _Paint) -> List[str]:
    if stop["baseline"]:
        count = plural(stop["records_on_file"], "record")
        start = f"    Starting point: {count} on file in this room."
        return [start] + _area_lines(stop["state"], paint)
    lines = _record_lines(stop["new_records"], paint)
    if stop["changed"]:
        return lines + _area_lines(stop["changes"], paint)
    return lines + ["    No change since the previous request: the answer is the same."]


def _stop_lines(
    number: int, stop: Mapping[str, Any], proof: Optional[Mapping[str, Any]], paint: _Paint
) -> List[str]:
    who = _safe(stop["viewer"] if stop["refused"] else stop["viewer_name"])
    head = f"[{number}] {_safe(stop['clock'])}  request {_safe(stop['question'])}  {who}"
    lines = ["", paint(_BOLD, head)]
    if stop["refused"]:
        lines.append("    Refused: this viewer holds no current grant. Nothing is shown.")
    else:
        lines.extend(_granted_lines(stop, paint))
        lines.extend(_act_lines(stop["still_needs_to_act"], paint))
    if proof is not None:
        lines.append(_proof_line(proof, paint))
    return lines


# --- the proofs ------------------------------------------------------------


def _twice_lines(twice: Mapping[str, Any], paint: _Paint) -> List[str]:
    same = sum(1 for proof in twice["proofs"] if proof["identical"])
    lines = ["", paint(_BOLD, "Replay proof ") + _verdict(twice["passed"], paint)]
    lines += _para(
        f"Requests answered twice: {twice['requests']}. Identical both times and when "
        f"recomputed from the records: {same}."
    )
    lines += _para(
        f"Reminders: {'never' if twice['at_most_one_reminder'] else 'AT SOME POINT'} more "
        f"than one visible; {plural(len(twice['reminder_log']), 'effective change')} logged, "
        f"{plural(twice['repeats_ignored'], 'repeat')} ignored; "
        f"{twice['reminders_visible_at_end']} visible at the end."
    )
    if twice["drafts_held_at_end"] is not None:
        lines += _para(f"Drafts: {twice['drafts_held_at_end']} held for review, 0 sent.")
    state = "unchanged" if twice["store_unchanged"] else "CHANGED"
    return lines + _para(f"Records in memory: {state}. No answer wrote anything back.")


def _count(value: Optional[int]) -> str:
    """A count, or a dash where the work cap deferred it."""
    return "-" if value is None else str(value)


def _event_lines(feed: Mapping[str, Any]) -> List[str]:
    lines = [
        f"     #  {'time':>8}  {'record':<{_NOUN_WIDTH}} {'id':<14} "
        f"{'1st':<9}{'2nd':<10}{'re-answered':>12}  changed"
    ]
    for event in feed["events"][:_MAX_EVENTS]:
        lines.append(
            f"    {event['sequence']:>2}  {_safe(event['clock']):>8}  "
            f"{_noun(event['table']):<{_NOUN_WIDTH}} {_safe(event['id']):<14} "
            f"{_safe(event['first']):<9}{_safe(event['replay']):<10}"
            f"{event['re_answered']:>12}  {_count(event['answers_changed']):>7}"
        )
        lines.extend(_block("", _safe(event["label"]), 8))
    if len(feed["events"]) > _MAX_EVENTS:
        more = plural(len(feed["events"]) - _MAX_EVENTS, "more delivery", "more deliveries")
        lines.append(f"    ... and {more} (all are listed with --json)")
    return lines


def _lag() -> str:
    return textsafe.span(CORRECTION_LAG_SECONDS // 60)


def _correction_lines(fix: Optional[Mapping[str, Any]], paint: _Paint) -> List[str]:
    if fix is None:
        return _para("Correction: no described mail or handoff to correct in this replay.")
    what = _safe(record_ref(fix["table"], fix["id"]))
    change = f"{_safe(fix['field'])} changed from {_safe(fix['was'])} to {_safe(fix['now'])}"
    lines = _para(
        f"Correction: {what} ({_safe(fix['label'])}) delivered again, recorded {_lag()} later "
        f"with {change}: {_safe(fix['first'])}, then {_safe(fix['replay'])}; "
        f"{fix['re_answered']} re-answered, {_count(fix['answers_changed'])} changed. "
        f"{plural(fix['answers_differing_from_uncorrected'], 'answer')} now differ from before "
        "the correction, and all equal a full load of the corrected files "
        f"(sha256 {_safe(fix['sha256'])} vs {_safe(fix['full_load_sha256'])}):"
    )
    lines[-1] += " " + _verdict(fix["passed"], paint)
    return lines


def _feed_summary(feed: Mapping[str, Any], paint: _Paint) -> List[str]:
    repeats = "were all ignored" if feed["all_repeats_ignored"] else "were NOT all ignored"
    lines = _para(
        f"Duplicates: {feed['duplicates_ignored']} of the {feed['deliveries']} deliveries listed "
        f"were repeats; they caused {feed['re_answered_on_replay_total']} re-answers. Repeats "
        f"of every later record {repeats}."
    )
    if feed["batched"]:
        lines += _para(BATCHED_NOTICE)
    lines += _para(
        f"All {feed['answers_compared']} answers after the last delivery compared with a full "
        f"load (sha256 {_safe(feed['sha256'])} vs {_safe(feed['full_load_sha256'])}):"
    )
    lines[-1] += " " + _verdict(feed["matches_full_load"], paint)
    for item in feed["out_of_order"]:
        lines.append(
            f"    Out of order, {_safe(item['order'])} (sha256 {_safe(item['sha256'])}): "
            + _verdict(item["matches_full_load"], paint)
        )
    return lines + _correction_lines(feed["correction"], paint)


def _live_lines(feed: Mapping[str, Any], paint: _Paint) -> List[str]:
    if not feed["available"]:
        return ["", paint(_BOLD, "Live feed"), "    Nothing to show for this viewer."]
    lines = ["", paint(_BOLD, "Live feed ") + _verdict(feed["passed"], paint)]
    lines += _para(
        f"Start: only what existed at {_safe(feed['starts_clock'])}. Each later record of the "
        f"room is then delivered twice, in time order. {_safe_long(feed['events_scope'])}"
    )
    return lines + _event_lines(feed) + _feed_summary(feed, paint)


def _input_lines(source: Mapping[str, Any], paint: _Paint) -> List[str]:
    state = _verdict(source["unchanged"], paint)
    if not source["unchanged"]:
        return ["", f"Input files after the run: {state} - the folder was modified"]
    return [
        "",
        f"Input files after the run: {state} - {plural(source['files'], 'file')} unchanged, "
        f"sha256 {_safe(source['sha256'])[:DIGEST_LENGTH]}",
    ]


# --- the whole report ------------------------------------------------------


def _header(report: Mapping[str, Any], paint: _Paint) -> List[str]:
    chosen = report["selection"]
    head = (
        f"Replay of one renewal - organisation {_safe(chosen['org'])}, "
        f"task {_safe(chosen['task'])}"
    )
    if chosen["task_title"]:
        head += f": {_safe(chosen['task_title'])}"
    scope = "" if chosen["viewer"] is None else f" by viewer {_safe(chosen['viewer'])}"
    day = f", from {_safe(chosen['starts_on'])}" if chosen.get("starts_on") else ""
    lines = [
        paint(_BOLD, head),
        f"Requests: {chosen['requests']}{scope}, in time order. Times are India time (IST){day}.",
    ]
    if chosen.get("capped"):
        lines.append(f"Only the first {REQUEST_LIMIT} requests in time order are replayed.")
    return lines + [_safe_long(report["notice"])]


def render(report: Mapping[str, Any], color: bool = False) -> str:
    """Render a report from ``chief.replay.build_report`` as text for a terminal."""
    paint = _Paint(color)
    lines = _header(report, paint)
    proofs = {proof["question"]: proof for proof in report.get("twice", {}).get("proofs", ())}
    for number, stop in enumerate(report["stops"], 1):
        lines.extend(_stop_lines(number, stop, proofs.get(stop["question"]), paint))
    if "twice" in report:
        lines.extend(_twice_lines(report["twice"], paint))
    if "live" in report:
        lines.extend(_live_lines(report["live"], paint))
    if "input" in report:
        lines.extend(_input_lines(report["input"], paint))
    return "\n".join(lines)
