"""The data of an explanation as text for a terminal.

Rendering reads only the data :func:`chief.explaining.model.explain` built,
so any other front end can read the same data and say the same thing.
Decision codes stay in the data; a reader sees their labels.
"""

from __future__ import annotations

import textwrap
from types import MappingProxyType
from typing import Any, Callable, List, Mapping, Optional, Tuple

from chief import rules
from chief.explaining.case import label, when
from chief.explaining.model import OWNER
from chief.records import REMINDER_TABLE
from chief.textsafe import clean, inr, inr_signed, percent, span
from chief.wording import REMINDER_LABELS, TABLE_NOUNS, action_label, plural, record_ref

__all__ = ["render"]

_WIDTH = 78
_PARA_LIMIT = 2000
# Field labels are padded to one column: "Latest valid offer:" plus a space.
_LABEL_WIDTH = 20
# Evidence labels name a record: "access grant " plus a 13-character id, a
# colon and a space. A longer id still gets its space and wraps beneath.
_EVIDENCE_WIDTH = 29
_BOLD, _RED, _GREEN, _YELLOW, _RESET = "1", "1;31", "1;32", "1;33", "0"
_VERDICT_COLOUR: Mapping[str, str] = MappingProxyType(
    {"reserved": _GREEN, "not_reserved": _RED, "window_missed": _RED}
)

# Stands in for a space that must not become a line break. Cleaned record
# text never contains it, because cleaning folds every kind of white space
# into a plain space.
_TIE = " "

Explanation = Mapping[str, Any]


class _Page:
    """Collects the lines of one rendering; colour is applied here only.

    ``solid`` lists phrases that are never split across lines. The exact
    words a request must open with end in a space, and a line break there
    would hide it.
    """

    __slots__ = ("lines", "color", "solid")

    def __init__(self, color: bool, solid: Tuple[str, ...] = ()) -> None:
        self.lines: List[str] = []
        self.color = color
        self.solid = solid

    def paint(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[{_RESET}m" if self.color else text

    def heading(self, text: str, code: str = _BOLD) -> None:
        if self.lines:
            self.lines.append("")
        self.lines.append(self.paint(clean(text, _WIDTH), code))

    def para(self, text: str, indent: int = 2, bullet: str = "", code: str = "") -> None:
        """Add wrapped prose; a bullet hangs so that follow-on lines align.

        ``code`` colours the bullet. It is applied after wrapping, so colour
        never changes where a line breaks.
        """
        lead = " " * indent + bullet
        # The data is already clean. Cleaning again here means the page is
        # safe to print whoever built the data it was handed.
        text = clean(text, _PARA_LIMIT)
        for phrase in self.solid:
            text = text.replace(phrase, phrase.replace(" ", _TIE))
        wrapped = textwrap.wrap(
            text,
            width=_WIDTH,
            initial_indent=lead,
            subsequent_indent=" " * len(lead),
            break_long_words=False,
            break_on_hyphens=False,
        ) or [lead.rstrip()]
        if code and bullet:
            wrapped[0] = " " * indent + self.paint(bullet, code) + wrapped[0][len(lead):]
        self.lines.extend(line.replace(_TIE, " ") for line in wrapped)

    def field(self, name: str, text: str, width: int = _LABEL_WIDTH) -> None:
        self.para(text, bullet=f"{name}: ".ljust(width))

    def block(self, text: str) -> None:
        """Add text whose own line breaks matter, such as the body of a draft."""
        for line in text.split("\n"):
            if line:
                self.para(line, indent=4, bullet="| ")
            else:
                self.lines.append("    |")


def render(explanation: Explanation, color: bool = False) -> str:
    """Render the data from :func:`~chief.explaining.model.explain` as terminal text."""
    if not explanation["access"]["granted"]:
        return explanation["message"] + "\n"
    prefix = explanation["buses"]["hold_prefix"]
    page = _Page(color, () if prefix is None else (f"\"{prefix}\"",))
    for section in _SECTIONS:
        section(page, explanation)
    return "\n".join(page.lines) + "\n"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _nouns(table: str, count: int) -> str:
    """The reader's noun for records of ``table``, plural when there are several."""
    noun = TABLE_NOUNS.get(table, table)
    if count == 1:
        return noun
    return f"{noun[:-1]}ies" if noun.endswith("y") else f"{noun}s"


# --- question and verdict --------------------------------------------------


def _render_question(page: _Page, data: Explanation) -> None:
    question = data["question"]
    page.heading(f"QUESTION {question['id']}")
    page.para(f"\"{question['text']}\"")
    asked = question["asked"]
    page.para(
        f"Asked by {label(question['asked_by'])} at {asked['text']} on {asked['day']}. "
        "All times are India time."
    )
    page.para(f"Task: {question['task']['title']} ({question['task']['id']}).")
    page.para(
        "Supplier cut-off: " + _cutoff_words(question["cutoff"], question["minutes_to_cutoff"])
    )


def _cutoff_words(cutoff: Optional[Mapping[str, str]], minutes: Optional[int]) -> str:
    if cutoff is None or minutes is None:
        return "unknown, because the agreement cannot be read."
    if minutes < 0:
        return f"{cutoff['text']}. It passed {span(minutes)} ago."
    return f"{cutoff['text']}. {_capital(span(minutes))} left."


def _render_verdict(page: _Page, data: Explanation) -> None:
    verdict = data["verdict"]
    code = _VERDICT_COLOUR.get(verdict["status"], _YELLOW)
    page.heading(f"VERDICT ON THE BUSES: {verdict['headline']}", code)
    page.para(verdict["summary"])
    if verdict["missing"]:
        page.para("Missing: a message that " + "; ".join(verdict["missing"]) + ".")


# --- buses -----------------------------------------------------------------


def _render_buses(page: _Page, data: Explanation) -> None:
    buses = data["buses"]
    page.heading("BUSES - what can be done about the reservation")
    page.field("Owner now", _owner_sentence(buses))
    promise = buses["promise"]
    page.field(
        "Promise",
        f"a written request by {when(promise['due'])}. State: {promise['state']} "
        f"({promise['reason']}).",
    )
    if not buses["known"]:
        page.field("Booking desk", "unknown, because the agreement cannot be read.")
        return
    page.field("Booking desk", f"{buses['desk']} (lot {buses['lot']})")
    page.field("Cut-off", _cutoff_words(buses["cutoff"], buses["minutes_to_cutoff"]))
    receipt = buses["receipt"]
    if receipt is not None:
        page.field("Receipt", _receipt_sentence(receipt))
    else:
        page.para("A request counts only if it:")
        for need in buses["valid_request"]:
            page.para(need, indent=4, bullet="- ")
    attempts = buses["attempts_set_aside"]
    if attempts:
        page.para(
            f"{plural(attempts, 'message')} looked like a reservation attempt and did "
            "not count. See EVIDENCE SET ASIDE."
        )


def _receipt_sentence(receipt: Mapping[str, Any]) -> str:
    return (
        f"mail {receipt['id']}, delivered {when(receipt['delivered'])} by "
        f"{label(receipt['sender'])}, the {receipt['sender_role']}. "
        f"The promise was {receipt['timing']}."
    )


def _owner_sentence(buses: Mapping[str, Any]) -> str:
    owner = label(buses["owner"])
    handoff = buses["handoff"]
    if handoff is None:
        return f"{owner}. No handoff has been accepted, so the task owner is still responsible."
    return (
        f"{owner}, by handoff {handoff['id']} accepted at {when(handoff['accepted'])}. "
        f"Before that: {label(buses['task_owner'])}."
    )


# --- price -----------------------------------------------------------------


def _render_price(page: _Page, data: Explanation) -> None:
    price = data["price"]
    page.heading("PRICE - what can be agreed to pay (a separate decision)")
    _render_charges(page, price["charges"])
    _render_offer(page, price["offer"])
    _render_policy(page, price)
    _render_sign_offs(page, price)
    page.field("Supplier contact", _contact_sentence(price["contact"]))
    page.para(price["caution"])


def _render_charges(page: _Page, charges: Mapping[str, Any]) -> None:
    if not charges["available"]:
        page.field("Agreement", f"not usable: {charges['reason']}.")
        return
    page.field(
        "Originally signed",
        f"{inr(charges['original_annual'])} a year (fleet only, agreement {charges['source']})",
    )
    riders = "; ".join(
        f"rider {rider['series']} {rider['id']}: {inr_signed(rider['change_annual'])}"
        for rider in charges["riders"]
    )
    page.field(
        "Paid today",
        f"{inr(charges['current_annual'])} a year ({riders or 'no rider in effect'})",
    )


def _render_offer(page: _Page, offer: Mapping[str, Any]) -> None:
    if not offer["available"]:
        page.field("Latest valid offer", f"none: {offer['reason']}.")
        return
    page.field(
        "Latest valid offer",
        f"{inr(offer['annual'])} a year (revision {offer['revision']}, quote "
        f"{offer['quote']}, letter {offer['letter']} received {when(offer['received'])})",
    )
    page.field(
        "  made up of",
        f"fleet {inr(offer['fleet_annual'])} + mandatory dispatch "
        f"{inr(offer['dispatch_annual'])}",
    )
    page.field("Change", _change_sentence(offer))
    if offer["headline"] is not None:
        page.field("Headline figure", _headline_sentence(offer["headline"]))
    page.field(
        "One-time charge",
        f"mobilisation {inr(offer['mobilisation_once'])}, paid once. It is not part "
        "of the yearly cost.",
    )
    page.field("Year-one total", f"{inr(offer['year_one_total'])} (yearly cost plus mobilisation)")


def _more_or_less(change: Mapping[str, Any]) -> Tuple[str, str, str]:
    """An amount and rate without sign, and the word that carries the sign."""
    word = "less" if change["amount"] < 0 else "more"
    return inr(abs(change["amount"])), percent(abs(change["bps"])), word


def _change_sentence(offer: Mapping[str, Any]) -> str:
    amount, rate, word = _more_or_less(offer["increase"])
    text = f"{amount} a year {word} than is paid today ({rate})."
    original = offer["increase_over_original"]
    if original is not None:
        amount, rate, word = _more_or_less(original)
        text += f" Against the original signed charge: {amount} {word} ({rate})."
    return text


def _headline_sentence(headline: Mapping[str, Any]) -> str:
    fleet, real = headline["fleet_only"], headline["real"]
    opening = (
        f"The supplier's letter says {fleet['percent']}. That counts"
        if headline["stated_in_letter"]
        else f"A supplier's headline percentage of {fleet['percent']} would count"
    )
    return (
        f"{opening} the fleet line only ({inr(fleet['amount'])}). It leaves out the "
        f"mandatory dispatch charge of {inr(headline['left_out_annual'])} a year. "
        f"The real change is {real['percent']} ({inr(real['amount'])})."
    )


def _render_policy(page: _Page, price: Mapping[str, Any]) -> None:
    policy = price["policy"]
    if not policy["available"]:
        page.field("Policy limits", f"none: {policy['reason']}.")
        return
    page.field(
        "Policy limits",
        f"increase up to {policy['max_percent']}; year one up to "
        f"{inr(policy['year_one_limit'])} (policy {policy['id']})",
    )
    if not price["offer"]["available"]:
        return
    rate = "OVER the limit" if policy["rate_over"] else "within the limit"
    year_one = (
        f"OVER the limit by {inr(policy['year_one_excess'])}"
        if policy["year_one_over"]
        else "within the limit"
    )
    page.field("  against them", f"increase {rate}; year one {year_one}.")


def _render_sign_offs(page: _Page, price: Mapping[str, Any]) -> None:
    votes = price["sign_offs"]
    if votes is None or votes["quote"] is None:
        page.field("Price cleared", "NO. There is nothing to sign off.")
        return
    page.para(
        f"Sign-offs on this exact quote (revision {votes['revision']}, quote {votes['quote']}):"
    )
    page.para(_vote_sentence("VP", votes["vp"]), indent=4, bullet="- ")
    page.para(_vote_sentence("Finance", votes["finance"]), indent=4, bullet="- ")
    page.field("Price cleared", "YES, both sign-offs count." if price["cleared"] else "NO.")


def _vote_sentence(role: str, vote: Mapping[str, Any]) -> str:
    who = f"{role} {label(vote['officer'])}"
    needed = " or ".join(f"\"{word}\"" for word in vote["must_say"])
    if vote["sign_off"] is None:
        return f"{who}: no sign-off on this quote. Needed: {needed}."
    said = f"{who}: \"{vote['decision']}\" (sign-off {vote['sign_off']}, {when(vote['signed'])})."
    return f"{said} Counts." if vote["counts"] else f"{said} Does not count; needed: {needed}."


def _contact_sentence(contact: Mapping[str, Any]) -> str:
    state = "PAUSED by the VP." if contact["paused"] else "not paused."
    if contact["instruction"] is None:
        return f"{state} The policy VP has written no instruction on this task."
    return (
        f"{state} Latest VP instruction (chat message {contact['instruction']}, "
        f"{when(contact['written'])}): \"{contact['text']}\""
    )


# --- next ------------------------------------------------------------------

# Each reminder decision in words that open with its label from the shared
# wording, so a reminder reads the same here as in a replay.
_REMINDER_WORDS: Mapping[str, str] = MappingProxyType(
    {
        rules.CREATE: "{label} for {owner}, to ring at {ring}.",
        rules.KEEP: "{label}{ref} for {owner} as it is; it rings at {ring}.",
        rules.REPLACE: (
            "{label}{ref}, which is set for {old}, so that it is for {owner} and "
            "rings at {ring}. There is still only one reminder."
        ),
        rules.CANCEL: "{label}{ref}: it is no longer needed.",
        rules.NO_REMINDER: "{label} is needed.{closed}",
    }
)


def _render_next(page: _Page, data: Explanation) -> None:
    step = data["next"]
    page.heading("WHO NEEDS TO DO WHAT NOW")
    page.field("Action", f"{action_label(step['action'])}. {step['meaning']}")
    page.field("Why", f"{_capital(step['why'])}.")
    responsible = step["responsible"]
    page.field("Who", f"{label(responsible)}, the {responsible['role']}.")
    if step["reservation_open"] and responsible["role"] != OWNER:
        page.field("Also", f"{label(step['owner'])}, the owner, still owns the open reservation.")
    page.field("Reminder", _reminder_sentence(step))


def _reminder_sentence(step: Mapping[str, Any]) -> str:
    reminder = step["reminder"]
    template = _REMINDER_WORDS.get(reminder["decision"])
    if template is None:
        return reminder["text"]
    ledger = reminder["ledger"]
    text = template.format(
        label=_capital(REMINDER_LABELS[reminder["decision"]]),
        ref=f" {ledger}" if ledger else "",
        owner=label(step["owner"]),
        old=label(reminder["ledger_owner"]),
        ring=when(reminder["ring"]),
        closed=f" {_capital(record_ref(REMINDER_TABLE, ledger))} is already closed."
        if ledger
        else "",
    )
    if reminder["surface_now"]:
        text += " That time has passed, so it is shown now and keeps its original time."
    return text


# --- evidence --------------------------------------------------------------


def _render_evidence(page: _Page, data: Explanation) -> None:
    page.heading("EVIDENCE - the record behind each claim")
    for claim in data["evidence"]:
        ref = record_ref(claim["table"], claim["record_id"])
        page.field(_capital(ref), claim["claim"], width=_EVIDENCE_WIDTH)


def _render_set_aside(page: _Page, data: Explanation) -> None:
    aside = data["set_aside"]
    page.heading(f"EVIDENCE SET ASIDE - {plural(aside['total'], 'record')} that did not count")
    mistake = aside["tempting_mistake"]
    if mistake is not None:
        page.para(
            f"{mistake['why_tempting']} Why it does not count: {mistake['why_set_aside']}. "
            f"{mistake['if_counted']}",
            bullet="TEMPTING MISTAKE: ",
            code=_YELLOW,
        )
    for group in aside["groups"]:
        page.para(f"{group['title']} ({group['total']}):")
        for reason in group["reasons"]:
            page.para(_reason_sentence(group["table"], reason), indent=4, bullet="- ")
        if group["more_reasons"]:
            more = plural(group["more_reasons"], "more reason")
            page.para(f"and {more}.", indent=4, bullet="- ")


def _reason_sentence(table: str, reason: Mapping[str, Any]) -> str:
    """One reason with the records it set aside, for example ``mail x1, 3:27 pm``."""
    records = reason["records"]
    detailed = any(record["detail"] for record in records)
    shown = ("; " if detailed else ", ").join(
        f"{record['record_id']}, {record['detail']}" if record["detail"] else record["record_id"]
        for record in records
    )
    more = reason["count"] - len(records)
    tail = f" and {more} more" if more else ""
    return f"{reason['reason']}: {_nouns(table, reason['count'])} {shown}{tail}"


# --- prepared for review ---------------------------------------------------


def _render_prepared(page: _Page, data: Explanation) -> None:
    prepared = data["prepared"]
    page.heading("PREPARED FOR REVIEW - simulated, nothing has been sent")
    reminder = prepared["reminder"]
    page.para(f"Internal reminder [{reminder['status']}] - internal only")
    page.para(f"To: {reminder['to']}", indent=4)
    page.para(f"Subject: {reminder['subject']}", indent=4)
    page.block(reminder["body"])
    draft = prepared["supplier_draft"]
    if draft is None:
        page.para("Supplier draft: none. " + _no_draft_reason(prepared["supplier_draft_withheld"]))
        return
    page.para(f"Supplier draft [{draft['status']}] - capacity only, for a person to review")
    page.para(f"To: {draft['to']}", indent=4)
    page.para(f"Subject: {draft['subject']}", indent=4)
    page.block(draft["body"])
    page.para(
        "It holds no price, limit, approval or internal note. To count it must go "
        "from the owner's or the procurement lead's own address.",
        indent=4,
    )


def _no_draft_reason(withheld: Optional[str]) -> str:
    if withheld:
        return f"It was withheld: {withheld}."
    step = action_label(rules.REQUEST_HOLD).lower()
    return f"A supplier draft is prepared only when the next step is to {step}."


_SECTIONS: Tuple[Callable[[_Page, Explanation], None], ...] = (
    _render_question,
    _render_verdict,
    _render_buses,
    _render_price,
    _render_next,
    _render_evidence,
    _render_set_aside,
    _render_prepared,
)
