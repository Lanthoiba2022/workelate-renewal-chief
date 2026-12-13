"""Unindexed reference answerer for the renewal questions.

Deliberately naive: the tables are loaded once as plain lists and every
question re-scans them in full, parsing timestamps and document text on
demand. Nothing is indexed, cached or shared between questions, which makes
this module the yardstick the indexed engine is timed and cross-checked
against. It imports nothing but the standard library.

Loading follows the same contract as the engine, written out again here: a
row with a field of the wrong type is skipped and counted; an unreadable access
row whose organisation, room and viewer can be read closes the room to that
viewer from its instant (at every instant if its instant cannot be read); an
unreadable task row leaves that task's questions unanswered; and of two
versions of one record the later, then the one whose content sorts higher, is
the only one kept.

Usage: python3 chief/baseline.py <data-folder> > answers.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, TextIO, Tuple

IST = timezone(timedelta(hours=5, minutes=30))
TABLES = ("access", "chat", "documents", "handoffs", "mail", "policy",
          "reminders", "signoffs", "staff", "tasks")
ROOM_TABLES = ("chat", "documents", "handoffs", "mail", "policy", "reminders", "signoffs")
GROUPS = ("agreement", "price", "approval", "followup", "next")
TERMS_OF_CHARGE = ("month", "year", "once")
REMINDER_LEAD = timedelta(minutes=15)
PAUSE_PREFIX = "Pause supplier contact"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
# Instants within a day of the ends of the calendar cannot be shifted to India
# time without overflowing, so they are treated as unreadable.
FIRST_SECOND = (datetime.min.replace(tzinfo=timezone.utc) - EPOCH) // SECOND + 86400
LAST_SECOND = (datetime.max.replace(tzinfo=timezone.utc) - EPOCH) // SECOND - 86400
# Only ASCII whitespace makes a line blank.
BLANK = " \t\r\n\x0b\x0c"
# Loaded alongside the tables: (org, id) of tasks with an unreadable row.
UNREADABLE_TASKS = "unreadable tasks"
# How many skipped rows are described; the rest are only counted.
NOTES_KEPT = 20
# Longer digit runs are not amounts of money, and converting them is not
# portable across interpreter versions.
MAX_DIGITS = 18

# No nested quantifiers, so a hostile document cannot trigger runaway backtracking.
LOT = re.compile(r"\bSchedule\s+(\S+?)\.(?:\s|$)")
SUPPLIER = re.compile(r"Only offers from\s+(\S+)\s+count\b")
BOOKING = re.compile(r"Write to\s+(\S+)\s+before\s+(\S+)\s+to\b")
# One explicit grammar instead of the interpreter's own parser, whose accepted
# spellings differ between Python versions: the same folder must give the
# same answers everywhere. Every quantifier is bounded, so matching is linear.
STAMP = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt ]([0-9]{2}):([0-9]{2})"
    r"(?::([0-9]{2})(?:[.,]([0-9]{1,9}))?)?"
    r"(?:[Zz]|([+-])([0-9]{2})(?::?([0-9]{2}))?)")

Row = Mapping[str, Any]
Room = Mapping[str, List[Row]]


class DataError(ValueError):
    """An input file that cannot be read as UTF-8 JSON Lines."""


class Terms(NamedTuple):
    """What the signed agreement and its riders in force establish."""

    source: str
    riders: List[str]
    lot: str
    supplier: str
    desk: str
    cutoff: datetime
    original: int
    current: int


class Offer(NamedTuple):
    """The supplier quotation that currently counts, with its figures."""

    quote: str
    letter: str
    annual: int
    increase: int
    year_one: int


def instant(value: Any) -> Optional[datetime]:
    """Parse an ISO timestamp carrying ``Z`` or a numeric offset; None if unusable.

    A time without an offset is refused: it cannot be ordered against the
    others. So is a fraction of a second other than zero, which a whole
    second cannot hold. The result is always in UTC, so later arithmetic
    never mixes zones.
    """
    match = STAMP.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction, sign, off_hours, off_minutes = match.groups()
    hours, minutes = int(off_hours or 0), int(off_minutes or 0)
    if (fraction or "").strip("0") or hours > 23 or minutes > 59:
        return None
    try:
        local = datetime(int(year), int(month), int(day), int(hour), int(minute),
                         int(second or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    offset = (hours * 3600 + minutes * 60) * (-1 if sign == "-" else 1)
    seconds = (local - EPOCH) // SECOND - offset
    if not FIRST_SECOND <= seconds <= LAST_SECOND:
        return None
    return EPOCH + timedelta(seconds=seconds)


def stamp(moment: Optional[datetime]) -> Optional[str]:
    """Format an instant as India time to the minute."""
    if moment is None:
        return None
    local = moment.astimezone(IST)
    # Built by hand: strftime pads early years differently between platforms.
    return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}+05:30".format(
        local.year, local.month, local.day, local.hour, local.minute)


def reached(value: Any, now: datetime) -> bool:
    """True when the timestamp parses and is at or before ``now``."""
    moment = instant(value)
    return moment is not None and moment <= now


def visible(rows: Sequence[Row], org: Any, room: Any, now: datetime) -> List[Row]:
    """Rows of one organisation and room recorded by ``now`` (inclusive)."""
    return [r for r in rows
            if r.get("org") == org and r.get("room") == room and reached(r.get("at"), now)]


def matching(rows: Sequence[Row], **wanted: Any) -> List[Row]:
    """Rows whose fields equal every given value; a null identifies nothing.

    Without that guard a policy naming no officer would match every
    anonymous sign-off or chat.
    """
    if any(value is None for value in wanted.values()):
        return []
    return [r for r in rows if all(r.get(k) == v for k, v in wanted.items())]


def recorded(row: Row) -> Tuple[datetime, str]:
    """Ordering key: parsed instant first, id second so ties stay deterministic."""
    return (instant(row.get("at")) or EPOCH, str(row.get("id")))


def latest(rows: Sequence[Row]) -> Optional[Row]:
    """The most recently recorded row, or None."""
    return max(rows, key=recorded) if rows else None


def charges(text: Any) -> List[Tuple[str, Optional[int], str]]:
    """Table lines ``label | INR amount | term`` of a document.

    The amount is None when a line is laid out as a charge but its amount or
    term cannot be read, so callers can tell "unknown" from "nothing".
    """
    found = []
    for line in str(text or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 2:
            continue
        amount = None
        if len(cells) == 3 and cells[1].startswith("INR") and cells[2] in TERMS_OF_CHARGE:
            digits = cells[1][3:].replace(",", "").strip()
            if digits.isascii() and digits.isdigit() and len(digits) <= MAX_DIGITS:
                amount = int(digits)
        found.append((cells[0], amount, cells[-1]))
    return found


def yearly(text: Any, label: str, one_off: bool = False, required: bool = False) -> Optional[int]:
    """Twelve-month cost of the lines named exactly ``label``.

    None when such a line cannot be read, or when ``required`` and none of
    them recurs: an unreadable charge is unknown, not zero. One-off lines
    never recur, so they only count when ``one_off`` asks for the first-year
    view.
    """
    total, recurs = 0, False
    for name, amount, term in charges(text):
        if name != label:
            continue
        if amount is None:
            return None
        if term != "once":
            total, recurs = total + amount * (12 if term == "month" else 1), True
        elif one_off:
            total += amount
    return total if recurs or not required else None


def round_half_away(numerator: int, denominator: int) -> int:
    """Integer quotient rounded to nearest, halves away from zero."""
    magnitude = (2 * abs(numerator) + denominator) // (2 * denominator)
    return magnitude if numerator >= 0 else -magnitude


def has_access(access: Sequence[Row], org: Any, room: Any, person: Any, moment: datetime) -> bool:
    """True when the person's latest access entry in the room by ``moment`` is a grant.

    Fails closed twice over: entries sharing the latest instant must all be
    grants, and an entry whose time cannot be read denies outright, because
    it may be a revocation that can no longer be put in order.
    """
    rows = matching(access, org=org, room=room, viewer=person)
    stamps = [instant(r.get("at")) for r in rows]
    if any(at is None for at in stamps):
        return False
    past = [(at, r) for at, r in zip(stamps, rows) if at <= moment]
    if not past:
        return False
    newest = max(at for at, _ in past)
    return all(r.get("state") == "grant" for at, r in past if at == newest)


def riders_in_force(source: Any, documents: Sequence[Row], now: datetime) -> List[Row]:
    """Per series, the latest recorded signed amendment already in effect."""
    signed = [d for d in matching(documents, kind="amendment", parent=source, status="signed")
              if reached(d.get("effective"), now)]
    chosen: List[Row] = []
    for doc in signed:
        newest = latest([d for d in signed if d.get("series") == doc.get("series")])
        if newest is not None and newest not in chosen:
            chosen.append(newest)
    return chosen


def read_terms(task: Row, documents: Sequence[Row], now: datetime) -> Optional[Terms]:
    """Derive the agreement terms from the task's signed source, if fully readable.

    A draft, a document of another kind or a contract with an unreadable
    clause or charge is treated like a missing one: half-understood terms
    must never produce a figure or a reservation claim.
    """
    source = latest(matching(documents, id=task.get("source"), kind="agreement", status="signed"))
    if source is None:
        return None
    text = str(source.get("text") or "")
    lot, supplier, booking = LOT.search(text), SUPPLIER.search(text), BOOKING.search(text)
    cutoff = instant(booking.group(2)) if booking else None
    if not (lot and supplier and booking and cutoff):
        return None
    riders = riders_in_force(source.get("id"), documents, now)
    original = yearly(text, "Fleet", required=True)
    standby = [yearly(r.get("text"), "Standby vehicles") for r in riders]
    credit = [yearly(r.get("text"), "Service credit") for r in riders]
    if original is None or any(amount is None for amount in standby + credit):
        return None
    current = original + sum(standby) - sum(credit)
    return Terms(str(source.get("id")), sorted(str(r.get("id")) for r in riders), lot.group(1),
                 supplier.group(1), booking.group(1), cutoff, original, current)


def is_open_quote(doc: Row, terms: Terms, now: datetime) -> bool:
    """An issued, effective, unblocked quotation on this agreement and lot."""
    ends = doc.get("access_ends")
    blocked = ends is not None and not (instant(ends) is not None and now < instant(ends))
    return (doc.get("kind") == "quotation" and doc.get("parent") == terms.source
            and doc.get("status") == "issued" and doc.get("lot") == terms.lot
            and type(doc.get("revision")) is int
            and reached(doc.get("effective"), now) and not blocked)


def supplier_letters(quote: Row, mail: Sequence[Row], supplier: str) -> List[Row]:
    """Received mails from exactly the agreed supplier sender carrying the quote."""
    return [m for m in matching(mail, delivery="received", sender=supplier)
            if isinstance(m.get("files"), list) and quote.get("id") in m["files"]]


def read_offer(terms: Terms, room: Room, now: datetime) -> Optional[Offer]:
    """Highest eligible revision, cited with its most recent qualifying letter.

    When several documents share that revision, the one the supplier mailed
    most recently is the offer on the table. If its mandatory lines cannot be
    read the price is unknown; an older revision is never substituted.
    """
    ranked = []
    for doc in room["documents"]:
        if not is_open_quote(doc, terms, now):
            continue
        letter = latest(supplier_letters(doc, room["mail"], terms.supplier))
        if letter is not None:
            ranked.append(((doc["revision"], recorded(letter), recorded(doc)), doc, letter))
    if not ranked or terms.current <= 0:
        return None
    _, quote, letter = max(ranked, key=lambda entry: entry[0])
    text = quote.get("text")
    fleet, dispatch = yearly(text, "Fleet", required=True), yearly(text, "Dispatch")
    setup = yearly(text, "Mobilisation", one_off=True)
    if fleet is None or dispatch is None or setup is None:
        return None
    annual = fleet + dispatch
    return Offer(str(quote.get("id")), str(letter.get("id")), annual,
                 annual - terms.current, annual + setup)


def is_number(value: Any) -> bool:
    """A usable numeric limit; an absent or malformed limit constrains nothing."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def over_limit(policy: Row, terms: Terms, offer: Offer) -> bool:
    """Strictly above the policy's rate limit or its year-one limit."""
    max_bps, ceiling = policy.get("max_bps"), policy.get("year_one_limit")
    # Cross-multiplied so the exact rate, not the rounded one, meets the limit.
    rate_over = is_number(max_bps) and 10000 * offer.increase > max_bps * terms.current
    return bool(rate_over or (is_number(ceiling) and offer.year_one > ceiling))


def read_approval(task: Row, room: Room, terms: Optional[Terms],
                  offer: Optional[Offer]) -> Optional[Dict[str, Any]]:
    """Policy limits, officer sign-offs on the exact quote and the VP's instruction."""
    policy = latest(room["policy"])
    if policy is None:
        # Nothing to judge against: no officer can have cleared anything.
        return {"instruction": None, "paused": False, "policy": None, "vp": None,
                "finance": None, "over_limit": False, "cleared": False}
    over = over_limit(policy, terms, offer) if terms and offer else False
    # The latest vote on this exact quote stands whatever it says, so a later
    # hold or withdrawal supersedes an earlier approval.
    vp, finance = (latest(matching(room["signoffs"], quote=offer.quote, by=policy.get(role)))
                   if offer else None for role in ("vp", "finance"))
    vp_ok = vp is not None and vp.get("decision") in (
        ("exception",) if over else ("approved", "exception"))
    finance_ok = finance is not None and finance.get("decision") == "cleared"
    instruction = latest(matching(room["chat"], writer=policy.get("vp"), link=task.get("id")))
    order = str(instruction.get("text") or "") if instruction else ""
    return {"instruction": instruction.get("id") if instruction else None,
            "paused": order.startswith(PAUSE_PREFIX),
            "policy": policy.get("id"), "vp": vp.get("id") if vp else None,
            "finance": finance.get("id") if finance else None,
            "over_limit": over, "cleared": vp_ok and finance_ok}


def owner_at(task: Row, handoffs: Sequence[Row], moment: datetime) -> Tuple[Any, Optional[str]]:
    """Responsible person and accepted handoff id as of ``moment``."""
    accepted = [h for h in matching(handoffs, task=task.get("id"), status="accepted")
                if reached(h.get("at"), moment)]
    last = latest(accepted)
    return (last.get("to"), last.get("id")) if last else (task.get("owner"), None)


def address_of(staff: Sequence[Row], org: Any, person: Any) -> Optional[str]:
    """Address of the organisation's staff member with this id, if it has one.

    Loading keeps one version per id, so at most one row matches.
    """
    listed = matching(staff, org=org, id=person)
    email = listed[-1].get("email") if listed else None
    return email if isinstance(email, str) else None


def may_reserve(task: Row, mail: Row, sent: datetime, room: Room, staff: Sequence[Row],
                viewer: Any) -> bool:
    """Whether the sender was the owner when the mail went out, or is the lead.

    The lead is the authorised viewer asking the question; the owner is
    whoever was responsible at the sending instant, not whoever is now.
    People are matched on their exact address inside the organisation, never
    by name, so a namesake or an outside address reserves nothing.
    """
    sender, org = mail.get("sender"), task.get("org")
    if not isinstance(sender, str):
        return False
    owner = owner_at(task, room["handoffs"], sent)[0]
    return sender in (address_of(staff, org, viewer), address_of(staff, org, owner))


def find_receipt(task: Row, terms: Optional[Terms], room: Room, staff: Sequence[Row],
                 viewer: Any) -> Optional[Row]:
    """First delivered HOLD for the exact lot sent to the desk by the then-owner or the lead.

    Without readable terms there is no desk or lot, so nothing can count.
    """
    if terms is None:
        return None
    opened = instant(task.get("at"))
    prefix = "HOLD {} / ".format(terms.lot)
    hits = []
    for mail in matching(room["mail"], delivery="delivered", to=terms.desk):
        sent = instant(mail.get("at"))
        if opened is None or sent is None or not opened <= sent < terms.cutoff:
            continue
        if not str(mail.get("body") or "").startswith(prefix):
            continue
        if may_reserve(task, mail, sent, room, staff, viewer):
            hits.append(mail)
    return min(hits, key=recorded) if hits else None


def read_followup(task: Row, terms: Optional[Terms], room: Room, staff: Sequence[Row],
                  viewer: Any, due: datetime, now: datetime) -> Dict[str, Any]:
    """Owner, promise and reservation state as of the question, for the lead asking it."""
    owner, handoff = owner_at(task, room["handoffs"], now)
    receipt = find_receipt(task, terms, room, staff, viewer)
    if receipt is not None:
        state = "kept" if reached(receipt.get("at"), due) else "late"
    elif terms is not None and now >= terms.cutoff:
        state = "expired"
    else:
        state = "open" if now <= due else "overdue"
    return {"owner": owner, "handoff": handoff, "due": stamp(due), "state": state,
            "receipt": receipt.get("id") if receipt else None}


def read_next(task: Row, room: Room, approval: Optional[Mapping[str, Any]],
              followup: Mapping[str, Any], due: datetime) -> Dict[str, Any]:
    """First applicable action and the single-reminder proposal."""
    ledger = latest(matching(room["reminders"], task=task.get("id")))
    live = ledger if ledger is not None and ledger.get("status") == "open" else None
    state, verdict = followup["state"], approval or {}
    if state in ("kept", "late", "expired"):
        action = "escalate" if state == "expired" else "closed"
        ring: Optional[datetime] = None
        reminder = "cancel" if live else "none"
    else:
        action = ("pause_contact" if verdict.get("paused")
                  else "review_price" if verdict.get("cleared") else "request_hold")
        # The reminder keeps its original time even once that time has passed.
        ring = due - REMINDER_LEAD
        same = (live is not None and live.get("owner") == followup["owner"]
                and instant(live.get("due")) == ring)
        reminder = "create" if live is None else "keep" if same else "replace"
    return {"action": action, "reminder": reminder, "ring": stamp(ring),
            "ledger": ledger.get("id") if ledger else None}


def answer(question: Mapping[str, Any],
           tables: Mapping[str, List[Row]]) -> Dict[str, Optional[dict]]:
    """Answer one question from a full scan of the tables as they stood at its instant."""
    result: Dict[str, Optional[dict]] = {group: None for group in GROUPS}
    now, org, viewer = instant(question.get("at")), question.get("org"), question.get("viewer")
    asked = (org, viewer, question.get("task"))
    if now is None or not all(isinstance(key, str) and key for key in asked):
        return result
    if matching(tables.get(UNREADABLE_TASKS, []), org=org, id=question.get("task")):
        return result
    task = latest([t for t in matching(tables["tasks"], org=org, id=question.get("task"))
                   if reached(t.get("at"), now)])
    if task is None or task.get("room") is None:
        return result
    if not has_access(tables["access"], org, task["room"], viewer, now):
        return result
    room = {name: visible(tables[name], org, task["room"], now) for name in ROOM_TABLES}
    terms = read_terms(task, room["documents"], now)
    offer = read_offer(terms, room, now) if terms else None
    if terms:
        result["agreement"] = {"source": terms.source, "riders": terms.riders, "lot": terms.lot,
                               "desk": terms.desk, "cutoff": stamp(terms.cutoff),
                               "original": terms.original, "current": terms.current}
    if terms and offer:
        result["price"] = {"quote": offer.quote, "letter": offer.letter, "annual": offer.annual,
                           "increase": offer.increase,
                           "bps": round_half_away(10000 * offer.increase, terms.current),
                           "year_one": offer.year_one}
    result["approval"] = read_approval(task, room, terms, offer)
    due = instant(task.get("due"))
    if due:
        followup = read_followup(task, terms, room, tables["staff"], viewer, due, now)
        result["followup"] = followup
        result["next"] = read_next(task, room, result["approval"], followup, due)
    return result


def note(notes: Optional[List[Optional[str]]], where: str, reason: str) -> None:
    """Count one skipped row in ``notes``; only the first few are described."""
    if notes is None:
        return
    if len(notes) >= NOTES_KEPT:
        notes.append(None)
        return
    text = " ".join("".join(c if c.isprintable() else " " for c in reason).split())
    notes.append("{}: {}".format(where, text[:200]))


def read_rows(path: Path, notes: Optional[List[Optional[str]]] = None
              ) -> List[Tuple[int, Dict[str, Any]]]:
    """``(line number, object)`` for every JSON object of a JSON Lines file, in file order.

    A file that is not UTF-8 raises ``DataError`` naming it. A line that is
    not a JSON object is skipped and described in ``notes``, without echoing
    any of its content.
    """
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise DataError("{}: not valid UTF-8".format(path)) from None
    rows = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip(BLANK):
            continue
        try:
            row = json.loads(line[1:] if line.startswith("\ufeff") else line)
        except (ValueError, RecursionError) as error:
            detail = ("{} at column {}".format(error.msg, error.colno)
                      if isinstance(error, json.JSONDecodeError) else "unusable value")
            note(notes, "{}:{}".format(path.name, number), "invalid JSON ({})".format(detail))
            continue
        if isinstance(row, dict):
            rows.append((number, row))
        else:
            note(notes, "{}:{}".format(path.name, number), "expected a JSON object")
    return rows


# What each table's fields must hold for a row to be usable, in the order the
# engine keeps them. A row failing any of these is skipped.
NAME, MAYBE_NAME, PROSE, MOMENT, MAYBE_MOMENT, WHOLE, MAYBE_WHOLE, NAMES, TEXT = range(9)
ROOM_FIELDS = (("id", NAME), ("org", NAME), ("room", NAME), ("at", MOMENT))
FIELDS: Mapping[str, Tuple[Tuple[str, int], ...]] = {
    "access": ROOM_FIELDS + (("viewer", NAME), ("state", NAME)),
    "chat": ROOM_FIELDS + (("writer", NAME), ("link", MAYBE_NAME), ("text", PROSE)),
    "documents": ROOM_FIELDS + (
        ("kind", NAME), ("status", NAME), ("title", PROSE), ("parent", MAYBE_NAME),
        ("effective", MAYBE_MOMENT), ("series", MAYBE_NAME), ("revision", MAYBE_WHOLE),
        ("lot", MAYBE_NAME), ("access_ends", MAYBE_MOMENT), ("text", TEXT)),
    "handoffs": ROOM_FIELDS + (("task", NAME), ("to", NAME), ("status", NAME)),
    "mail": ROOM_FIELDS + (
        ("delivery", NAME), ("sender", MAYBE_NAME), ("to", MAYBE_NAME), ("subject", PROSE),
        ("body", PROSE), ("files", NAMES)),
    "policy": ROOM_FIELDS + (
        ("vp", MAYBE_NAME), ("finance", MAYBE_NAME), ("max_bps", WHOLE),
        ("year_one_limit", WHOLE), ("note", PROSE)),
    "reminders": ROOM_FIELDS + (
        ("task", NAME), ("owner", NAME), ("due", MOMENT), ("status", NAME)),
    "signoffs": ROOM_FIELDS + (("quote", NAME), ("by", NAME), ("decision", NAME)),
    "staff": (("id", NAME), ("org", NAME), ("name", PROSE), ("email", MAYBE_NAME)),
    "tasks": ROOM_FIELDS + (
        ("source", MAYBE_NAME), ("owner", NAME), ("due", MOMENT), ("title", PROSE),
        ("summary", PROSE)),
}


class Unusable(ValueError):
    """A row field that cannot be read."""


def field_value(value: Any, kind: int) -> Any:
    """The comparable form of one field, or ``Unusable`` when it cannot be read."""
    if value is None and kind in (MAYBE_NAME, MAYBE_MOMENT, MAYBE_WHOLE):
        return None
    if kind in (PROSE, TEXT) and value is None:
        value = ""
    if kind in (NAME, MAYBE_NAME, PROSE, TEXT) and isinstance(value, str):
        if kind == NAME and not value:
            raise Unusable("empty")
        # Text stands in by digest: a document keeps no prose once parsed.
        return (hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()
                if kind == TEXT else value)
    if kind in (MOMENT, MAYBE_MOMENT):
        moment = instant(value)
        if moment is None:
            raise Unusable("not a timestamp with an offset")
        return (moment - EPOCH) // SECOND
    if kind in (WHOLE, MAYBE_WHOLE):
        if type(value) is int:
            return value
        if type(value) is float and value.is_integer():
            return int(value)
        raise Unusable("not a whole number")
    if kind == NAMES:
        if value is None:
            return ()
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return tuple(dict.fromkeys(value))
    raise Unusable("wrong type")


def content(table: str, row: Row) -> Optional[str]:
    """The row's content as one comparable string, or None when a field cannot be read."""
    values = []
    for field, kind in FIELDS[table]:
        try:
            values.append(field_value(row.get(field), kind))
        except Unusable:
            return None
    return repr(tuple(values))


def readable(value: Any) -> bool:
    """A non-empty string, the only usable form of an identifier."""
    return isinstance(value, str) and value != ""


def load(folder: Path, notes: Optional[List[Optional[str]]] = None) -> Dict[str, List[Row]]:
    """The ten record tables as plain lists of dicts, plus the unreadable tasks.

    Of several versions of one record (same table, organisation and id) only
    the one recorded last is kept, or on the same instant the one whose
    content sorts higher, so the order rows arrive in never matters. A row
    that cannot be read is skipped and described in ``notes``; see the module
    notes for the access and task rows it leaves a mark for.
    """
    tables: Dict[str, List[Row]] = {}
    unreadable_tasks: List[Row] = []
    closed: List[Row] = []
    for name in TABLES:
        path = Path(folder) / (name + ".jsonl")
        if not path.is_file():
            raise DataError("missing data file: {}".format(path))
        kept: Dict[Tuple[Any, Any], Tuple[Tuple[int, str], Row]] = {}
        for number, row in read_rows(path, notes):
            key = content(name, row)
            if key is None:
                note(notes, "{}:{}".format(path.name, number), "a field cannot be read")
                org = row.get("org")
                placed = all(readable(row.get(f)) for f in ("org", "room", "viewer"))
                if name == "access" and placed:
                    at = row.get("at") if instant(row.get("at")) else None
                    closed.append({"org": org, "room": row["room"], "viewer": row["viewer"],
                                   "at": at, "state": None})
                elif name == "tasks" and readable(org) and readable(row.get("id")):
                    unreadable_tasks.append({"org": org, "id": row["id"]})
                continue
            rank = (0 if name == "staff" else (instant(row["at"]) - EPOCH) // SECOND, key)
            held = kept.get((row["org"], row["id"]))
            if held is None or rank > held[0]:
                kept[(row["org"], row["id"])] = (rank, row)
        tables[name] = [row for _, row in kept.values()]
    tables["access"] = tables["access"] + closed
    tables[UNREADABLE_TASKS] = unreadable_tasks
    return tables


def question_key(question: Row) -> Tuple[Any, ...]:
    """What a question asks, for telling an exact replay from a reused id."""
    asked = [question.get(field) for field in ("org", "viewer", "task", "at")]
    moment = instant(asked[3])
    if moment is not None and all(readable(value) for value in asked[:3]):
        return (asked[0], asked[1], asked[2], moment)
    return ("unreadable", json.dumps(asked, sort_keys=True))


def read_questions(path: Path, notes: Optional[List[Optional[str]]] = None) -> List[Row]:
    """The questions to answer, in file order.

    A line without a usable id is skipped; an exact replay of an id is
    dropped; an id reused for a different question is a ``DataError``. A
    question whose other fields cannot be read stays, to be answered with
    nulls.
    """
    if not path.is_file():
        raise DataError("missing questions file: {}".format(path))
    questions, seen = [], {}
    for number, question in read_rows(path, notes):
        where = "{}:{}".format(path.name, number)
        question_id = question.get("id")
        if not readable(question_id):
            note(notes, where, "the question has no usable id and is skipped")
            continue
        key = question_key(question)
        if key[0] == "unreadable":
            note(notes, where, "a field cannot be read; answered with nulls")
        if question_id not in seen:
            seen[question_id] = key
            questions.append(question)
        elif seen[question_id] != key:
            raise DataError("{}: question id {!r} is reused for a different question".format(
                where, question_id))
    return questions


def run(folder: Path, out: TextIO, notes: Optional[List[Optional[str]]] = None) -> int:
    """Answer every question in file order, one JSON object per line; return the count."""
    if not Path(folder).is_dir():
        raise DataError("data folder not found: {}".format(folder))
    tables = load(folder, notes)
    questions = read_questions(Path(folder) / "questions.jsonl", notes)
    for number, question in enumerate(questions, 1):
        try:
            groups = answer(question, tables)
        except Exception as error:  # one unusable record must not stop the other answers
            # Fail closed, and name only the position and the kind of fault:
            # record content never reaches the log.
            print("baseline: question {} withheld after an internal error ({})".format(
                number, type(error).__name__), file=sys.stderr)
            groups = {group: None for group in GROUPS}
        out.write(json.dumps({"q": question.get("id"), **groups}, separators=(",", ":")) + "\n")
    return len(questions)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Command-line entry point: ``baseline.py <data-folder>`` writes answers to stdout."""
    parser = argparse.ArgumentParser(description="Unindexed reference answerer.")
    parser.add_argument("folder", type=Path, help="data folder holding the .jsonl tables")
    args = parser.parse_args(argv)
    notes: List[Optional[str]] = []
    try:
        run(args.folder, sys.stdout, notes)
        # Flushed here so a closed pipe surfaces now rather than at interpreter exit.
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader went away (for example ``| head``). Point stdout at the
        # null device so the interpreter's exit-time flush stays quiet.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except (OSError, DataError) as error:
        print("baseline: {}".format(error), file=sys.stderr)
        return 1
    if notes:
        print("baseline: warning: skipped {} unreadable row{}; first: {}".format(
            len(notes), "" if len(notes) == 1 else "s", notes[0]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
