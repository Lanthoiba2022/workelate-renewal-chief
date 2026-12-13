"""The access gate and the five decisions, as pure functions of a snapshot.

A :class:`Snapshot` is one room of one organisation as it stood at a single
instant. It is the only way these rules reach data, so a rule cannot see
another organisation, another room or the future. Start times are inclusive;
end times, revocations and the booking cut-off are exclusive.

Each test that can disqualify a candidate returns the reason as text, or
``None`` when the candidate passes. Decisions and explanations share those
tests, so the two can never disagree about why a record was set aside.

Where the records are incomplete the rules decline to answer rather than
guess:

* no visible, signed, readable source contract with a recurring Fleet line:
  no agreement, no price and no receipt, because the booking desk, lot and
  cut-off are unknown; the follow-up is then ``open`` until the promise is
  due and ``overdue`` afterwards, never ``expired``;
* no eligible quotation, or a current charge that is not positive: no price,
  no sign-offs, not over a limit and not cleared;
* no policy: no officers, so no instruction, no pause and nothing cleared.

One ordering is a deliberate choice. Should a contract's cut-off fall at or
before the task's due time, the cut-off wins: from the cut-off onwards a
follow-up without a receipt is ``expired`` and the action is ``escalate``,
even though the promise itself is not yet due. No reservation can count after
the cut-off, so calling the follow-up ``open`` would promise something the
supplier no longer offers.
"""

from __future__ import annotations

from typing import Any, Dict, Hashable, List, NamedTuple, Optional, Tuple, cast

from chief.records import (
    ACCEPTED_OF,
    ACCESS_OF,
    AGREEMENT,
    AMENDMENTS_OF,
    CARRIERS_OF,
    CHATS_BY,
    DELIVERED,
    DELIVERED_TO,
    DOCUMENT_TABLE,
    POLICIES,
    QUOTATIONS_OF,
    REMINDERS_OF,
    SIGNOFFS_BY,
    STAFF_TABLE,
    Access,
    Chat,
    Document,
    Handoff,
    Mail,
    Policy,
    Reminder,
    Signoff,
    Staff,
    Task,
)
from chief.store import Room, Store
from chief.terms import AgreementTerms, first_year, has_recurring, recurring
from chief.timeutil import format_ist

__all__ = [
    "GROUPS",
    "Agreement",
    "Approval",
    "Decisions",
    "Followup",
    "NextStep",
    "Offer",
    "Snapshot",
    "decide",
    "followup_state",
    "open_snapshot",
]

GROUPS = ("agreement", "price", "approval", "followup", "next")

# Record vocabulary.
GRANT, REVOKE = "grant", "revoke"
SIGNED, ISSUED, DRAFT = "signed", "issued", "draft"
RECEIVED, BOUNCED = "received", "bounced"
LIVE = "open"
CLEARED, APPROVED, EXCEPTION = "cleared", "approved", "exception"

# Priced-line labels.
FLEET, DISPATCH, MOBILISATION = "Fleet", "Dispatch", "Mobilisation"
STANDBY, SERVICE_CREDIT = "Standby vehicles", "Service credit"
PRICED_LABELS = frozenset((FLEET, DISPATCH, MOBILISATION))

# Answer vocabulary.
KEPT, LATE, OPEN, OVERDUE, EXPIRED = "kept", "late", "open", "overdue", "expired"
CLOSED, ESCALATE, PAUSE_CONTACT = "closed", "escalate", "pause_contact"
REVIEW_PRICE, REQUEST_HOLD = "review_price", "request_hold"
CREATE, KEEP, REPLACE, CANCEL, NO_REMINDER = "create", "keep", "replace", "cancel", "none"

PAUSE_PREFIX = "Pause supplier contact"
HOLD_WORD = "HOLD "
RING_LEAD_SECONDS = 15 * 60
BPS_PER_UNIT = 10_000

LOT_DIFFERS = "lot field differs from agreement lot"


class Snapshot:
    """One room of one organisation at one instant, for one authorised viewer."""

    __slots__ = ("_store", "_room", "org", "task", "viewer", "now", "grant")

    def __init__(
        self, store: Store, room: Room, task: Task, viewer: str, now: int, grant: Access
    ) -> None:
        self._store = store
        self._room = room
        self.org = task.org
        self.task = task
        self.viewer = viewer
        self.now = now
        self.grant = grant

    def rows(
        self, index: str, key: Hashable = None, until: Optional[int] = None
    ) -> List[Any]:
        """Rows of one index recorded by ``until`` (never later than now), oldest first."""
        line = self._room.timeline(index, key)
        if line is None:
            return []
        return line.visible(self.now if until is None else min(until, self.now))

    def latest(
        self, index: str, key: Hashable = None, until: Optional[int] = None
    ) -> Optional[Any]:
        """The most recent row of one index recorded by ``until`` (never later than now)."""
        line = self._room.timeline(index, key)
        if line is None:
            return None
        return line.latest(self.now if until is None else min(until, self.now))

    def document(self, doc_id: Optional[str]) -> Optional[Document]:
        """A document by id, only if it is in this room and already recorded."""
        found = self._store.record(DOCUMENT_TABLE, self.org, doc_id)
        if found is None or found.room != self.task.room or found.at > self.now:
            return None
        return found

    def staff(self, staff_id: Optional[str]) -> Optional[Staff]:
        """A staff member of this organisation by id."""
        return self._store.record(STAFF_TABLE, self.org, staff_id)

    def staff_by_email(self, email: Optional[str]) -> Optional[Staff]:
        """A staff member of this organisation by exact address."""
        return None if email is None else self._store.staff_by_email(self.org, email)


def open_snapshot(
    store: Store, task: Optional[Task], viewer: str, now: int
) -> Optional[Snapshot]:
    """Apply the access gate; return a snapshot only for a current grant.

    ``task`` is the question's task as looked up in the question's own
    organisation, or ``None`` when that organisation has no such task. The
    viewer's latest access entry for the task's room, among those recorded by
    ``now``, must be a grant; an access row that could not be read leaves an
    entry that is not one. A revocation takes effect at its own instant,
    and when a grant and a revocation share the latest instant the revocation
    wins. An unknown task, a task not yet recorded and a missing grant are
    deliberately indistinguishable to the caller. A viewer whose access row
    could not be read, not even its instant, is refused at every instant.
    """
    if task is None or task.at > now:
        return None
    room = store.room(task.org, task.room)
    if room is None or viewer in room.denied:
        return None
    line = room.timeline(ACCESS_OF, viewer)
    entries = line.latest_tied(now) if line is not None else []
    if not entries or any(entry.state != GRANT for entry in entries):
        return None
    return Snapshot(store, room, task, viewer, now, entries[-1])


# --- agreement -------------------------------------------------------------


class Agreement(NamedTuple):
    """The signed contract with the amendments in effect."""

    source: Document
    terms: AgreementTerms
    riders: Tuple[Document, ...]
    original: int
    current: int

    def shape(self) -> Dict[str, Any]:
        """Return the group in the published output shape."""
        return {
            "source": self.source.id,
            "riders": [rider.id for rider in self.riders],
            "lot": self.terms.lot,
            "desk": self.terms.desk,
            "cutoff": format_ist(self.terms.cutoff),
            "original": self.original,
            "current": self.current,
        }


def source_flaw(task: Task, source: Optional[Document]) -> Optional[str]:
    """Why the task's source cannot serve as the contract, or ``None``."""
    if task.source is None:
        return "the task names no source document"
    if source is None:
        return "the source document is not visible in this room"
    if source.kind != AGREEMENT or source.status != SIGNED:
        return "the source document is not a signed agreement"
    if source.terms is None:
        return "the source text could not be read"
    if FLEET in source.unreadable:
        return "the source's Fleet charge could not be read"
    if not has_recurring(source.lines, FLEET):
        return "the source has no recurring Fleet line"
    return None


def rider_flaw(rider: Document, now: int) -> Optional[str]:
    """Why an amendment on the contract is not in force, or ``None``."""
    if rider.status != SIGNED:
        return "draft, not signed" if rider.status == DRAFT else f"{rider.status}, not signed"
    if rider.effective is None or rider.effective > now:
        return "not yet effective"
    return None


def rider_unreadable(rider: Document) -> bool:
    """Whether a rider's Standby or Service credit charge could not be read."""
    return STANDBY in rider.unreadable or SERVICE_CREDIT in rider.unreadable


def rider_delta(rider: Document) -> int:
    """Yearly change an amendment makes to the charge."""
    return recurring(rider.lines, STANDBY) - recurring(rider.lines, SERVICE_CREDIT)


def agreement(snap: Snapshot) -> Optional[Agreement]:
    """Read the contract and fold in the latest signed copy of each rider series.

    A copy must be both recorded and effective by now; among those, the most
    recently recorded copy of a series replaces the earlier ones.
    """
    found = snap.document(snap.task.source)
    if source_flaw(snap.task, found) is not None:
        return None
    # A source without a flaw is present and fully read. The casts restate
    # for a type checker what the gate above has already established.
    source = cast(Document, found)
    terms = cast(AgreementTerms, source.terms)
    newest: Dict[Optional[str], Document] = {}
    for rider in snap.rows(AMENDMENTS_OF, source.id):
        if rider_flaw(rider, snap.now) is None:
            newest[rider.series] = rider
    riders = tuple(sorted(newest.values(), key=_by_id))
    # A rider in force whose charge cannot be read leaves today's charge
    # unknown; guessing zero would understate it.
    if any(rider_unreadable(rider) for rider in riders):
        return None
    original = recurring(source.lines, FLEET)
    current = original + sum(rider_delta(rider) for rider in riders)
    return Agreement(source, terms, riders, original, current)


def _by_id(row: Any) -> str:
    return row.id


# --- price -----------------------------------------------------------------


class Offer(NamedTuple):
    """The supplier's valid quotation, priced against the current charge."""

    quote: Document
    letter: Mail
    annual: int
    current: int
    year_one: int

    @property
    def increase(self) -> int:
        """Yearly increase over the current charge; negative for a decrease."""
        return self.annual - self.current

    @property
    def bps(self) -> int:
        """The increase in basis points of the current charge, rounded."""
        return nearest_bps(self.increase, self.current)

    def shape(self) -> Dict[str, Any]:
        """Return the group in the published output shape."""
        return {
            "quote": self.quote.id,
            "letter": self.letter.id,
            "annual": self.annual,
            "increase": self.increase,
            "bps": self.bps,
            "year_one": self.year_one,
        }


def nearest_bps(increase: int, base: int) -> int:
    """Return 10,000 x increase / base to the nearest integer, halves away from zero.

    Integer arithmetic throughout, so no rate is ever blurred by a float.
    ``base`` must be positive.
    """
    magnitude = (2 * BPS_PER_UNIT * abs(increase) + base) // (2 * base)
    return magnitude if increase >= 0 else -magnitude


def quote_flaw(quote: Document, lot: str, now: int) -> Optional[str]:
    """Why a quotation on the contract cannot be used, or ``None``.

    The typed ``lot`` field decides, never a lot named in a title or letter.
    """
    if quote.status != ISSUED:
        return "draft, not issued" if quote.status == DRAFT else f"{quote.status}, not issued"
    if quote.lot != lot:
        return LOT_DIFFERS
    if quote.revision is None:
        return "no revision number"
    if quote.effective is None or quote.effective > now:
        return "not yet effective"
    if quote.access_ends is not None and now >= quote.access_ends:
        return "access ended"
    return None


def unpriceable(quote: Document) -> Optional[str]:
    """Why the chosen quotation cannot be priced, or ``None``.

    The offer on the table stays the offer on the table: when it cannot be
    read the price is unknown, and a lower revision is never substituted.
    """
    missing = sorted(quote.unreadable & PRICED_LABELS)
    if missing:
        return f"its {', '.join(missing)} charge could not be read"
    if not has_recurring(quote.lines, FLEET):
        return "it has no recurring Fleet line"
    return None


def is_letter(mail: Mail, supplier: str) -> bool:
    """Whether a mail carrying a quote came in from the contract's supplier sender."""
    return mail.delivery == RECEIVED and mail.sender == supplier


def letter_for(snap: Snapshot, quote: Document, supplier: str) -> Optional[Mail]:
    """The most recent received mail from the supplier sender carrying ``quote``."""
    for mail in reversed(snap.rows(CARRIERS_OF, quote.id)):
        if is_letter(mail, supplier):
            return mail
    return None


def price(snap: Snapshot, contract: Optional[Agreement]) -> Optional[Offer]:
    """Choose the highest eligible revision and price it against the current charge.

    Annual is Fleet plus the mandatory Dispatch; year one adds Mobilisation
    once. Optional and refundable lines never enter either figure.
    """
    if contract is None or contract.current <= 0:
        return None
    best = best_quote(snap, contract)
    if best is None:
        return None
    quote, letter = best
    if unpriceable(quote) is not None:
        return None
    annual = recurring(quote.lines, FLEET) + recurring(quote.lines, DISPATCH)
    year_one = annual + first_year(quote.lines, MOBILISATION)
    return Offer(quote, letter, annual, contract.current, year_one)


def best_quote(snap: Snapshot, contract: Agreement) -> Optional[Tuple[Document, Mail]]:
    """The highest eligible revision and its most recent qualifying letter."""
    lot, supplier = contract.terms.lot, contract.terms.supplier
    best: Optional[Tuple[Document, Mail]] = None
    best_rank: Tuple[Any, ...] = ()
    for quote in snap.rows(QUOTATIONS_OF, contract.source.id):
        if quote_flaw(quote, lot, snap.now) is not None:
            continue
        letter = letter_for(snap, quote, supplier)
        if letter is None:
            continue
        rank = (quote.revision, letter.at, letter.id, quote.at, quote.id)
        if best is None or rank > best_rank:
            best, best_rank = (quote, letter), rank
    return best


# --- approval --------------------------------------------------------------


class Approval(NamedTuple):
    """Where the quote stands against the room policy and its officers."""

    policy: Optional[Policy]
    instruction: Optional[Chat]
    paused: bool
    vp: Optional[Signoff]
    finance: Optional[Signoff]
    over_limit: bool
    cleared: bool

    def shape(self) -> Dict[str, Any]:
        """Return the group in the published output shape."""
        return {
            "instruction": _id(self.instruction),
            "paused": self.paused,
            "policy": _id(self.policy),
            "vp": _id(self.vp),
            "finance": _id(self.finance),
            "over_limit": self.over_limit,
            "cleared": self.cleared,
        }


def _id(row: Optional[Any]) -> Optional[str]:
    return None if row is None else row.id


def rate_over(offer: Offer, policy: Policy) -> bool:
    """Whether the exact increase rate is strictly above the policy's ``max_bps``.

    Cross-multiplied so the unrounded rate is compared, not the rounded bps.
    """
    return BPS_PER_UNIT * offer.increase > policy.max_bps * offer.current


def year_one_over(offer: Offer, policy: Policy) -> bool:
    """Whether the year-one total is strictly above the policy's limit."""
    return offer.year_one > policy.year_one_limit


def vp_approves(signoff: Optional[Signoff], over_limit: bool) -> bool:
    """Above a limit only an explicit exception counts; otherwise approval does too."""
    if signoff is None:
        return False
    if over_limit:
        return signoff.decision == EXCEPTION
    return signoff.decision in (APPROVED, EXCEPTION)


def approval(snap: Snapshot, offer: Optional[Offer]) -> Approval:
    """Judge the quote against the latest policy and its officers' sign-offs.

    Each officer's latest sign-off on the exact chosen quote is reported
    whatever it says. The instruction is the policy VP's latest chat linked to
    this task; chat can pause supplier contact but can never approve a price.
    """
    policy = snap.latest(POLICIES)
    if policy is None:
        return Approval(None, None, False, None, None, False, False)
    instruction = snap.latest(CHATS_BY, (snap.task.id, policy.vp))
    paused = instruction is not None and instruction.text.startswith(PAUSE_PREFIX)
    if offer is None:
        return Approval(policy, instruction, paused, None, None, False, False)
    over_limit = rate_over(offer, policy) or year_one_over(offer, policy)
    vp = snap.latest(SIGNOFFS_BY, (offer.quote.id, policy.vp))
    finance = snap.latest(SIGNOFFS_BY, (offer.quote.id, policy.finance))
    cleared = (
        finance is not None
        and finance.decision == CLEARED
        and vp_approves(vp, over_limit)
    )
    return Approval(policy, instruction, paused, vp, finance, over_limit, cleared)


# --- followup --------------------------------------------------------------


class Followup(NamedTuple):
    """Who owns the promise and whether a reservation reached the desk."""

    owner: str
    handoff: Optional[Handoff]
    due: int
    state: str
    receipt: Optional[Mail]

    def shape(self) -> Dict[str, Any]:
        """Return the group in the published output shape."""
        return {
            "owner": self.owner,
            "handoff": _id(self.handoff),
            "due": format_ist(self.due),
            "state": self.state,
            "receipt": _id(self.receipt),
        }


def owner_at(snap: Snapshot, when: int) -> Tuple[str, Optional[Handoff]]:
    """Who was responsible for the task at ``when``, and by which handoff.

    The task owner stays responsible until a handoff is accepted; a proposal
    changes nothing.
    """
    handoff = snap.latest(ACCEPTED_OF, snap.task.id, until=when)
    if handoff is None:
        return snap.task.owner, None
    return handoff.to, handoff


def hold_prefix(lot: str) -> str:
    """The exact opening a reservation request must have for ``lot``."""
    return f"{HOLD_WORD}{lot} / "


def may_reserve(snap: Snapshot, mail: Mail) -> bool:
    """Whether the sender was the owner when the mail was sent, or is the lead.

    The lead is the authorised viewer asking. People are matched on their
    exact address within the organisation, never on a name.
    """
    if mail.sender is None:
        return False
    lead = snap.staff(snap.viewer)
    if lead is not None and lead.email == mail.sender:
        return True
    owner = snap.staff(owner_at(snap, mail.at)[0])
    return owner is not None and owner.email == mail.sender


def hold_flaw(snap: Snapshot, contract: Agreement, mail: Mail) -> Optional[str]:
    """Why a mail is not a valid reservation, or ``None`` when it is one."""
    if mail.delivery != DELIVERED:
        if mail.delivery == BOUNCED:
            return "bounced"
        return "draft, never sent" if mail.delivery == DRAFT else f"{mail.delivery}, not delivered"
    if mail.to != contract.terms.desk:
        return "sent to a different address"
    if not mail.body.startswith(hold_prefix(contract.terms.lot)):
        return "lot differs" if mail.body.startswith(HOLD_WORD) else "not a HOLD request"
    if mail.at < snap.task.at:
        return "sent before the task existed"
    if mail.at >= contract.terms.cutoff:
        return "after cut-off"
    if not may_reserve(snap, mail):
        return "sender was neither owner at that time nor lead"
    return None


def find_receipt(snap: Snapshot, contract: Optional[Agreement]) -> Optional[Mail]:
    """The first delivered mail that validly reserves the lot, if any."""
    if contract is None:
        return None
    # Instants are whole seconds, so "strictly before the cut-off" is "by the
    # second before it".
    last_moment = contract.terms.cutoff - 1
    for mail in snap.rows(DELIVERED_TO, contract.terms.desk, until=last_moment):
        if hold_flaw(snap, contract, mail) is None:
            return mail
    return None


def followup_state(now: int, due: int, cutoff: Optional[int], receipt: Optional[Mail]) -> str:
    """Name the state of the promise at ``now``.

    A receipt settles it: ``kept`` when delivered by the promised time,
    ``late`` afterwards. Without one the supplier's cut-off is tested before
    the promise, so the state is ``expired`` from the cut-off onwards even if
    the promise was due later; ahead of the cut-off it is ``open`` through
    the due time and ``overdue`` after it. ``cutoff`` is ``None`` when no
    contract could be read, and then nothing ever expires.
    """
    if receipt is not None:
        return KEPT if receipt.at <= due else LATE
    if cutoff is not None and now >= cutoff:
        return EXPIRED
    return OPEN if now <= due else OVERDUE


def followup(snap: Snapshot, contract: Optional[Agreement]) -> Followup:
    """Report the owner as of now and the state of the promised reservation."""
    owner, handoff = owner_at(snap, snap.now)
    due = snap.task.due
    receipt = find_receipt(snap, contract)
    cutoff = None if contract is None else contract.terms.cutoff
    return Followup(owner, handoff, due, followup_state(snap.now, due, cutoff, receipt), receipt)


# --- next ------------------------------------------------------------------


class NextStep(NamedTuple):
    """The proposed action and what to do with the task's single reminder."""

    action: str
    reminder: str
    ring: Optional[int]
    ledger: Optional[Reminder]

    def shape(self) -> Dict[str, Any]:
        """Return the group in the published output shape."""
        return {
            "action": self.action,
            "reminder": self.reminder,
            "ring": None if self.ring is None else format_ist(self.ring),
            "ledger": _id(self.ledger),
        }


def choose_action(approved: Approval, follow: Followup) -> str:
    """Pick the first applicable action, in the order the guide lists them."""
    if follow.receipt is not None:
        return CLOSED
    if follow.state == EXPIRED:
        return ESCALATE
    if approved.paused:
        return PAUSE_CONTACT
    if approved.cleared:
        return REVIEW_PRICE
    return REQUEST_HOLD


def next_step(snap: Snapshot, approved: Approval, follow: Followup) -> NextStep:
    """Propose the action and reconcile the reminder with the ledger.

    The ledger is the latest recorded reminder row for the task; it is live
    only while that row is open. A reminder rings fifteen minutes before the
    promise and keeps that time even once it has passed, so an outstanding
    reminder is surfaced rather than silently moved.
    """
    action = choose_action(approved, follow)
    ledger = snap.latest(REMINDERS_OF, snap.task.id)
    live = ledger if ledger is not None and ledger.status == LIVE else None
    if follow.receipt is not None or follow.state == EXPIRED:
        return NextStep(action, NO_REMINDER if live is None else CANCEL, None, ledger)
    ring = follow.due - RING_LEAD_SECONDS
    if live is None:
        reminder = CREATE
    elif live.owner == follow.owner and live.due == ring:
        reminder = KEEP
    else:
        reminder = REPLACE
    return NextStep(action, reminder, ring, ledger)


# --- composition -----------------------------------------------------------


class Decisions(NamedTuple):
    """The five decisions for one snapshot, still as typed values."""

    agreement: Optional[Agreement]
    price: Optional[Offer]
    approval: Approval
    followup: Followup
    next: NextStep

    def shape(self) -> Dict[str, Optional[Dict[str, Any]]]:
        """Return the five groups in the published output shape."""
        return {
            "agreement": None if self.agreement is None else self.agreement.shape(),
            "price": None if self.price is None else self.price.shape(),
            "approval": self.approval.shape(),
            "followup": self.followup.shape(),
            "next": self.next.shape(),
        }


def decide(snap: Snapshot) -> Decisions:
    """Make the five decisions for one authorised snapshot."""
    contract = agreement(snap)
    offer = price(snap, contract)
    approved = approval(snap, offer)
    follow = followup(snap, contract)
    return Decisions(contract, offer, approved, follow, next_step(snap, approved, follow))
