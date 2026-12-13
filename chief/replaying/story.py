"""The timeline: each request's state in plain words and what changed since the last.

Every sentence is built from two granted scenes, so it can only mention what
those answers were allowed to see. Decision codes are shown with the labels
in :mod:`chief.wording`, the same words the explanation uses.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from chief import rules, textsafe
from chief.engine import Engine
from chief.records import CHAT_TABLE, HANDOFF_TABLE, MAIL_TABLE, POLICY_TABLE, SIGNOFF_TABLE
from chief.replaying.common import (
    AGREEMENT,
    APPROVAL,
    AREAS,
    FOLLOWUP,
    LABEL_LIMIT,
    NAME_LIMIT,
    NEXT,
    PRICE,
    REASON_LIMIT,
    Question,
    plain,
    when,
)
from chief.replaying.scene import Scene, Selection, on_file, record_entry, walk, window
from chief.simulator import VisibleReminder, clean
from chief.timeutil import format_ist, parse_instant
from chief.wording import REMINDER_LABELS, action_label, record_ref

__all__ = ["timeline"]

_money = textsafe.inr
_percent = textsafe.percent


def _rate(bps: int) -> str:
    return f"{'decrease' if bps < 0 else 'increase'} {_percent(abs(bps))}"


def _proposal(scene: Scene) -> str:
    """The reminder proposal in words, for example ``keep the reminder``."""
    code = scene.groups[NEXT]["reminder"]
    return REMINDER_LABELS.get(code, code)


def _step(code: str) -> str:
    return f'"{action_label(code)}"'


# --- the state of each area, in plain words --------------------------------


def _owner_basis(scene: Scene) -> str:
    handoff = scene.row(HANDOFF_TABLE, scene.groups[FOLLOWUP]["handoff"])
    if handoff is None:
        return "task owner; no accepted handoff"
    return f"{record_ref(HANDOFF_TABLE, handoff.id)} accepted at {scene.when(handoff.at)}"


def _state_responsibility(scene: Scene) -> List[str]:
    owner = scene.name(scene.groups[FOLLOWUP]["owner"])
    return [f"{owner} owns the promise ({_owner_basis(scene)})"]


def _offer(scene: Scene) -> str:
    offer = scene.groups[PRICE]
    current = offer["annual"] - offer["increase"]
    return (
        f"revision {scene.fact(PRICE, 'revision')}: yearly {_money(offer['annual'])}, "
        f"{_rate(offer['bps'])} ({_money(abs(offer['increase']))}) on the current "
        f"{_money(current)}; year one {_money(offer['year_one'])}"
    )


def _state_price(scene: Scene) -> List[str]:
    if scene.groups[AGREEMENT] is None:
        return ["No readable signed agreement, so there is no price to compare"]
    if scene.groups[PRICE] is None:
        return ["No valid offer on file"]
    return [f"Valid offer is {_offer(scene)}"]


def _decision(scene: Scene, officer: str) -> str:
    if scene.groups[APPROVAL][officer] is None:
        return "no sign-off"
    return clean(scene.fact(APPROVAL, f"{officer}_decision"), NAME_LIMIT) or "unknown"


def _limit_words(scene: Scene) -> str:
    if scene.groups[PRICE] is None:
        return "No offer to judge"
    over = scene.groups[APPROVAL]["over_limit"]
    return "Offer is over a policy limit" if over else "Offer is within both policy limits"


def _pause_words(approval: Mapping[str, Any]) -> str:
    if not approval["paused"]:
        return "supplier contact not paused"
    return f"supplier contact paused by the VP ({record_ref(CHAT_TABLE, approval['instruction'])})"


def _state_approval(scene: Scene) -> List[str]:
    approval = scene.groups[APPROVAL]
    if approval["policy"] is None:
        return ["No room policy on file, so no price can be cleared"]
    cleared = "both required approvals in place" if approval["cleared"] else "not cleared"
    return [
        f"{_limit_words(scene)}; VP sign-off: {_decision(scene, 'vp')}; "
        f"Finance sign-off: {_decision(scene, 'finance')}; {cleared}; {_pause_words(approval)}"
    ]


def _receipt(receipt: str) -> str:
    return f"receipt: {record_ref(MAIL_TABLE, receipt)}"


def _state_delivery(scene: Scene) -> List[str]:
    follow, contract = scene.groups[FOLLOWUP], scene.groups[AGREEMENT]
    basis = clean(scene.fact(FOLLOWUP, "state_basis"), LABEL_LIMIT)
    line = f"{follow['state']}: {basis}; promised for {scene.stamp(follow['due'])}"
    if contract is not None:
        line += f", supplier cut-off {scene.stamp(contract['cutoff'])}"
    if follow["receipt"] is not None:
        delivered = scene.stamp(scene.fact(FOLLOWUP, "receipt_at"))
        line += f"; delivered at {delivered} ({_receipt(follow['receipt'])})"
    return [line]


def _state_next(scene: Scene) -> List[str]:
    basis = clean(scene.fact(NEXT, "basis"), LABEL_LIMIT)
    return [f"{action_label(scene.groups[NEXT]['action'])}: {basis}"]


def _ring(scene: Scene, reminder: VisibleReminder) -> str:
    late = " (already passed: surface it now)" if scene.passed(reminder.ring) else ""
    return f"ring {scene.stamp(reminder.ring)}{late}"


def _state_reminder(scene: Scene) -> List[str]:
    proposal = _proposal(scene)
    proposal = proposal[:1].upper() + proposal[1:]
    if scene.shown is None:
        return [f"{proposal}: no reminder is shown"]
    owner = scene.name(scene.shown.owner)
    return [f"{proposal}: one reminder for {owner}, {_ring(scene, scene.shown)}"]


_STATE: Mapping[str, Callable[[Scene], List[str]]] = MappingProxyType(
    {
        "responsibility": _state_responsibility,
        "price": _state_price,
        "approval": _state_approval,
        "delivery": _state_delivery,
        "next_step": _state_next,
        "reminder": _state_reminder,
    }
)


# --- what changed between two granted requests -----------------------------


def _change_responsibility(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[FOLLOWUP], cur.groups[FOLLOWUP]
    if before["owner"] != after["owner"]:
        return [
            f"Owner changed from {prev.name(before['owner'])} to "
            f"{cur.name(after['owner'])} ({_owner_basis(cur)})"
        ]
    if before["handoff"] != after["handoff"]:
        return [f"{cur.name(after['owner'])} still owns the promise ({_owner_basis(cur)})"]
    return []


def _change_charge(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[AGREEMENT], cur.groups[AGREEMENT]
    if before is None and after is not None:
        return [f"The signed agreement can now be read: {_money(after['current'])} a year today"]
    if before is not None and after is None:
        return ["The signed agreement can no longer be read, so there is no price to compare"]
    if before is not None and after is not None and before["current"] != after["current"]:
        return [
            f"Current yearly charge is now {_money(after['current'])} "
            f"(was {_money(before['current'])})"
        ]
    return []


def _change_offer(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[PRICE], cur.groups[PRICE]
    if before == after:
        return []
    if after is None:
        return [f"No valid offer any more (was revision {prev.fact(PRICE, 'revision')})"]
    if before is None:
        return [f"Valid offer is now {_offer(cur)}"]
    revision = cur.fact(PRICE, "revision")
    if before["quote"] == after["quote"] and before["annual"] == after["annual"]:
        if before["bps"] == after["bps"]:
            letter = record_ref(MAIL_TABLE, after["letter"])
            return [f"Offer revision {revision} is now cited from {letter}"]
        return [f"Offer revision {revision}: {_rate(after['bps'])} (was {_percent(before['bps'])})"]
    return [
        f"Valid offer is now revision {revision}: {_rate(after['bps'])} "
        f"(was {_percent(before['bps'])}); yearly {_money(after['annual'])} "
        f"(was {_money(before['annual'])}); year one {_money(after['year_one'])}"
    ]


def _change_price(prev: Scene, cur: Scene) -> List[str]:
    return _change_charge(prev, cur) + _change_offer(prev, cur)


def _same_offer(prev: Scene, cur: Scene) -> bool:
    """An earlier sign-off is only comparable when it was given on the same offer."""
    before, after = prev.groups[PRICE], cur.groups[PRICE]
    return before is not None and after is not None and before["quote"] == after["quote"]


def _change_signoffs(prev: Scene, cur: Scene) -> List[str]:
    lines = []
    before, after = prev.groups[APPROVAL], cur.groups[APPROVAL]
    for officer, title in (("vp", "VP"), ("finance", "Finance")):
        if before[officer] == after[officer]:
            continue
        if after[officer] is None:
            lines.append(f"No {title} sign-off on the current offer yet")
            continue
        known = _same_offer(prev, cur) and before[officer] is not None
        was = f"; was {_decision(prev, officer)}" if known else ""
        lines.append(
            f"{title} sign-off on the current offer: {_decision(cur, officer)} "
            f"({record_ref(SIGNOFF_TABLE, after[officer])}){was}"
        )
    return lines


def _change_pause(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[APPROVAL], cur.groups[APPROVAL]
    if before["paused"] != after["paused"]:
        if after["paused"]:
            instruction = record_ref(CHAT_TABLE, after["instruction"])
            return [f"The VP paused supplier contact ({instruction})"]
        return ["The pause on supplier contact is lifted"]
    if before["instruction"] != after["instruction"] and after["instruction"] is not None:
        effect = "contact stays paused" if after["paused"] else "it does not pause contact"
        latest = record_ref(CHAT_TABLE, after["instruction"])
        return [f"Latest VP instruction on this task is now {latest}; {effect}"]
    return []


def _change_policy(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[APPROVAL], cur.groups[APPROVAL]
    lines = []
    if before["policy"] != after["policy"]:
        lines.append(
            "No room policy on file any more"
            if after["policy"] is None
            else f"Room policy is now {record_ref(POLICY_TABLE, after['policy'])}"
        )
    if before["over_limit"] != after["over_limit"]:
        was = "over a limit" if before["over_limit"] else "within both"
        lines.append(f"{_limit_words(cur)} (was {was})")
    return lines


def _change_approval(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[APPROVAL], cur.groups[APPROVAL]
    lines = _change_policy(prev, cur) + _change_signoffs(prev, cur)
    if before["cleared"] != after["cleared"]:
        lines.append(
            "Price now has both required approvals"
            if after["cleared"]
            else "Price no longer has both required approvals"
        )
    return lines + _change_pause(prev, cur)


def _change_receipt(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[FOLLOWUP], cur.groups[FOLLOWUP]
    if after["receipt"] is None:
        was = record_ref(MAIL_TABLE, before["receipt"])
        return [f"No valid reservation on record any more (was {was})"]
    held = "kept, within the promised time" if after["state"] == rules.KEPT else "late but held"
    delivered = cur.stamp(cur.fact(FOLLOWUP, "receipt_at"))
    return [f"Reservation delivered at {delivered}: {held} ({_receipt(after['receipt'])})"]


def _change_delivery(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[FOLLOWUP], cur.groups[FOLLOWUP]
    lines = []
    if before["due"] != after["due"]:
        lines.append(
            f"Promised time is now {cur.stamp(after['due'])} (was {prev.stamp(before['due'])})"
        )
    if before["receipt"] != after["receipt"]:
        lines.extend(_change_receipt(prev, cur))
    elif before["state"] != after["state"]:
        basis = clean(cur.fact(FOLLOWUP, "state_basis"), LABEL_LIMIT)
        lines.append(f"Promise is now {after['state']} (was {before['state']}): {basis}")
    return lines


def _change_next(prev: Scene, cur: Scene) -> List[str]:
    before, after = prev.groups[NEXT]["action"], cur.groups[NEXT]["action"]
    if before == after:
        return []
    basis = clean(cur.fact(NEXT, "basis"), LABEL_LIMIT)
    return [f"Next step changed from {_step(before)} to {_step(after)}: {basis}"]


def _why_withdrawn(scene: Scene) -> str:
    follow = scene.groups[FOLLOWUP]
    if follow["receipt"] is not None:
        return "the reservation is delivered"
    if follow["state"] == rules.EXPIRED:
        return "the supplier cut-off has passed"
    return "no reminder is proposed"


def _change_reminder(prev: Scene, cur: Scene) -> List[str]:
    before, after = cur.shown_before, cur.shown
    proposal = f"proposal: {_proposal(cur)}"
    if before == after:
        if prev.groups[NEXT]["reminder"] == cur.groups[NEXT]["reminder"]:
            return []
        count = "still one reminder" if after is not None else "still none shown"
        return [f"Reminder {proposal}; {count}"]
    if after is None:
        return [f"Reminder withdrawn ({proposal}): {_why_withdrawn(cur)}; none is shown"]
    if before is None:
        return [f"Reminder shown for {cur.name(after.owner)} ({proposal}), {_ring(cur, after)}"]
    if before.owner != after.owner:
        return [
            f"Reminder reassigned from {cur.name(before.owner)} to {cur.name(after.owner)} "
            f"({proposal}): still one reminder, {_ring(cur, after)}"
        ]
    return [f"Reminder moved ({proposal}): still one reminder, {_ring(cur, after)}"]


_CHANGES: Mapping[str, Callable[[Scene, Scene], List[str]]] = MappingProxyType(
    {
        "responsibility": _change_responsibility,
        "price": _change_price,
        "approval": _change_approval,
        "delivery": _change_delivery,
        "next_step": _change_next,
        "reminder": _change_reminder,
    }
)


# --- does the viewer still need to act? ------------------------------------


def _deadline(scene: Scene) -> str:
    contract = scene.groups[AGREEMENT]
    return "" if contract is None else f" before the {scene.stamp(contract['cutoff'])} cut-off"


def _act_closed(scene: Scene) -> Tuple[bool, str]:
    return False, (
        f"a valid reservation reached the booking desk "
        f"({_receipt(scene.groups[FOLLOWUP]['receipt'])}); price remains a separate decision"
    )


def _act_escalate(scene: Scene) -> Tuple[bool, str]:
    return True, (
        "the supplier cut-off passed with no valid reservation: flag the missed "
        "window internally and do not treat the capacity as secured"
    )


def _act_pause(scene: Scene) -> Tuple[bool, str]:
    owner = scene.name(scene.groups[FOLLOWUP]["owner"])
    return True, (
        f"the VP has paused supplier contact: ask {owner} to resolve the pause "
        f"internally{_deadline(scene)}"
    )


def _act_review(scene: Scene) -> Tuple[bool, str]:
    return True, (
        "both approvals are in place: review the approved figures; the reservation is "
        f"still open and a valid request must still reach the booking desk{_deadline(scene)}"
    )


def _act_hold(scene: Scene) -> Tuple[bool, str]:
    owner = scene.name(scene.groups[FOLLOWUP]["owner"])
    return True, (
        f"no valid reservation has reached the booking desk: {owner} should review "
        f"and send a capacity-only request{_deadline(scene)}"
    )


_ACT: Mapping[str, Callable[[Scene], Tuple[bool, str]]] = MappingProxyType(
    {
        rules.CLOSED: _act_closed,
        rules.ESCALATE: _act_escalate,
        rules.PAUSE_CONTACT: _act_pause,
        rules.REVIEW_PRICE: _act_review,
        rules.REQUEST_HOLD: _act_hold,
    }
)


def _needs_action(scene: Scene) -> Dict[str, Any]:
    """Whether the person asking still has something to do, and why."""
    decide = _ACT.get(scene.groups[NEXT]["action"])
    answer, reason = (True, "review the proposed next step") if decide is None else decide(scene)
    viewer = scene.question["viewer"]
    return {
        "viewer": viewer,
        "viewer_name": scene.name(viewer),
        "answer": answer,
        "reason": clean(reason, REASON_LIMIT),
    }


# --- the timeline ----------------------------------------------------------


def _shell(question: Question, start: int) -> Dict[str, Any]:
    """A stop that says only what the request itself said: the refused form."""
    instant = parse_instant(question["at"])
    return {
        "instant": format_ist(instant),
        "clock": when(instant, start),
        "question": question["id"],
        "viewer": question["viewer"],
        "refused": True,
        "viewer_name": None,
        "task_title": None,
        "groups": dict.fromkeys(rules.GROUPS),
        "baseline": False,
        "records_on_file": None,
        "new_records": [],
        "state": {area: [] for area in AREAS},
        "changes": {area: [] for area in AREAS},
        "changed": False,
        "still_needs_to_act": None,
        "reminder": None,
    }


def _reminder_view(scene: Scene) -> Dict[str, Any]:
    step, shown = scene.groups[NEXT], scene.shown
    return {
        "simulated": True,
        "proposal": step["reminder"],
        "proposal_label": _proposal(scene),
        "ring": step["ring"],
        "ledger": step["ledger"],
        "effect": scene.effect,
        "visible": 0 if shown is None else 1,
        "owner": None if shown is None else shown.owner,
        "owner_name": None if shown is None else scene.name(shown.owner),
        "surface_now": shown is not None and scene.passed(shown.ring),
    }


def _changes(scene: Scene, previous: Optional[Scene]) -> Dict[str, List[str]]:
    if previous is None:
        return {area: [] for area in AREAS}
    return {area: _CHANGES[area](previous, scene) for area in AREAS}


def _new_records(scene: Scene, previous: Optional[Scene]) -> List[Dict[str, Any]]:
    if previous is None:
        return []
    found = window(scene.room(), previous.instant, scene.instant)
    return [record_entry(scene, table, row) for table, row in found]


def _granted(scene: Scene, previous: Optional[Scene], start: int) -> Dict[str, Any]:
    stop = _shell(scene.question, start)
    task = scene.store.task(scene.org, scene.question["task"])
    changes = _changes(scene, previous)
    stop.update(
        refused=False,
        viewer_name=scene.name(scene.question["viewer"]),
        task_title=None if task is None else clean(task.title, LABEL_LIMIT),
        groups=dict(scene.groups),
        baseline=previous is None,
        records_on_file=on_file(scene.room(), scene.instant),
        new_records=_new_records(scene, previous),
        state={area: _STATE[area](scene) for area in AREAS},
        changes=changes,
        changed=any(changes.values()),
        still_needs_to_act=_needs_action(scene),
        reminder=_reminder_view(scene),
    )
    return stop


def timeline(engine: Engine, selection: Selection) -> List[Dict[str, Any]]:
    """Return one stop per replayed request about the selected task, in time order.

    A granted stop holds the five groups, the records that became visible in
    the room since the previous granted stop, the state of each area in plain
    words, what changed in each since that stop and whether the viewer still
    needs to act. The first granted stop is the baseline and lists no new
    records. A refused stop repeats only what the request itself said. Clock
    times name the day only when it differs from the first request's day.
    """
    stops: List[Dict[str, Any]] = []
    previous: Optional[Scene] = None
    walked = walk(engine, selection)
    start = parse_instant(walked[0][0]["at"]) if walked else 0
    for question, scene in walked:
        if scene is None:
            stops.append(_shell(question, start))
            continue
        stops.append(_granted(scene, previous, start))
        previous = scene
    return plain(stops)
