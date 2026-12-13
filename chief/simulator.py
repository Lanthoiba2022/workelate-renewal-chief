"""In-memory stand-ins for what a proposal could set in motion.

An answer may propose a reminder and may come with drafts. Neither leaves
this process: the reminder book records only what a person would see, and the
outbox only holds drafts for a person to review. Nothing here writes to the
input and nothing is ever sent, booked, signed or scheduled. The wording of a
draft is not decided here; the outbox keeps whatever it is handed.

Both are idempotent by construction. What is visible after a proposal is a
function of that proposal alone, so answering the same request any number of
times shows one reminder and holds one copy of each draft.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from chief import rules, textsafe

__all__ = [
    "BODY_LIMIT",
    "LABEL_LIMIT",
    "SHOWN",
    "UNCHANGED",
    "UNTOUCHED",
    "UPDATED",
    "WITHDRAWN",
    "Draft",
    "Outbox",
    "ReminderBook",
    "Transition",
    "VisibleReminder",
    "clean",
    "clean_block",
]

LABEL_LIMIT = 120
BODY_LIMIT = 2000


def clean(text: Any, limit: int = LABEL_LIMIT) -> str:
    """Return ``text`` as one safe line for a terminal or a draft.

    The same sanitiser as every other output, with a shorter default cap.
    """
    return textsafe.clean(text, limit)


def clean_block(text: Any, limit: int = BODY_LIMIT) -> str:
    """Return ``text`` as safe lines: like :func:`clean`, but line breaks stay."""
    if text is None or limit <= 0:
        return ""
    raw = text if isinstance(text, str) else str(text)
    lines = [textsafe.clean(line, limit) for line in raw.replace("\r\n", "\n").split("\n")]
    block = "\n".join(lines).strip("\n")
    if len(block) <= limit:
        return block
    return block[: max(limit - len(textsafe.ELLIPSIS), 0)].rstrip() + textsafe.ELLIPSIS[:limit]


# --- reminders -------------------------------------------------------------

SHOWN, UPDATED, WITHDRAWN = "shown", "updated", "withdrawn"
UNCHANGED, UNTOUCHED = "unchanged", "untouched"

_SHOWING = frozenset((rules.CREATE, rules.KEEP, rules.REPLACE))
_HIDING = frozenset((rules.CANCEL, rules.NO_REMINDER))


@dataclass(frozen=True)
class VisibleReminder:
    """The one reminder a person would see for a task of an organisation."""

    org: str
    task: str
    owner: str
    ring: str

    def to_dict(self) -> Dict[str, Any]:
        """Return the reminder as plain data."""
        return {"org": self.org, "task": self.task, "owner": self.owner, "ring": self.ring}


@dataclass(frozen=True)
class Transition:
    """What applying one proposal did to the visible reminder of a task."""

    org: str
    task: str
    proposal: Optional[str]
    effect: str
    before: Optional[VisibleReminder]
    after: Optional[VisibleReminder]

    def to_dict(self) -> Dict[str, Any]:
        """Return the transition as plain data."""
        return {
            "org": self.org,
            "task": self.task,
            "proposal": self.proposal,
            "effect": self.effect,
            "before": None if self.before is None else self.before.to_dict(),
            "after": None if self.after is None else self.after.to_dict(),
        }


def _proposed(
    org: str, task: str, next_group: Mapping[str, Any], followup_group: Mapping[str, Any]
) -> Optional[VisibleReminder]:
    """The reminder a proposal calls for, or ``None`` when it calls for none."""
    verb = next_group.get("reminder")
    if verb in _HIDING:
        return None
    if verb not in _SHOWING:
        raise ValueError(f"unknown reminder proposal: {clean(verb)!r}")
    owner, ring = followup_group.get("owner"), next_group.get("ring")
    if type(owner) is not str or type(ring) is not str or not owner or not ring:
        raise ValueError("a proposed reminder needs an owner and a ring time")
    return VisibleReminder(org, task, owner, ring)


class ReminderBook:
    """Reminders as people would see them: never more than one per task.

    The book is keyed by organisation and task. Applying a proposal sets the
    entry to exactly what that proposal calls for, which is why applying it
    again, or applying an identical later proposal, changes nothing. The log
    grows only when what is visible changes; repeats are merely counted.
    """

    __slots__ = ("_showing", "_log", "_repeats")

    def __init__(self) -> None:
        self._showing: Dict[Tuple[str, str], VisibleReminder] = {}
        self._log: List[Transition] = []
        self._repeats = 0

    def apply(
        self,
        org: str,
        task: str,
        next_group: Optional[Mapping[str, Any]],
        followup_group: Optional[Mapping[str, Any]],
    ) -> Transition:
        """Make the visible reminder match one answer's proposal.

        A refused answer carries no proposal; the book is then left exactly as
        it was, so a refusal can neither create nor remove anything.
        """
        key = (org, task)
        before = self._showing.get(key)
        if next_group is None or followup_group is None:
            return Transition(org, task, None, UNTOUCHED, before, before)
        after = _proposed(org, task, next_group, followup_group)
        verb = next_group.get("reminder")
        if after == before:
            self._repeats += 1
            return Transition(org, task, verb, UNCHANGED, before, after)
        if after is None:
            del self._showing[key]
            effect = WITHDRAWN
        else:
            self._showing[key] = after
            effect = SHOWN if before is None else UPDATED
        change = Transition(org, task, verb, effect, before, after)
        self._log.append(change)
        return change

    def visible(self, org: str, task: str) -> Optional[VisibleReminder]:
        """Return the reminder shown for a task, if one is."""
        return self._showing.get((org, task))

    def visible_count(self, org: str, task: str) -> int:
        """Return how many reminders are shown for a task: zero or one."""
        return 1 if (org, task) in self._showing else 0

    def reminders(self) -> List[VisibleReminder]:
        """Return every reminder shown, ordered by organisation and task."""
        return [self._showing[key] for key in sorted(self._showing)]

    @property
    def log(self) -> Tuple[Transition, ...]:
        """The effective transitions, oldest first. Repeats are not in it."""
        return tuple(self._log)

    @property
    def repeats(self) -> int:
        """How many applied proposals changed nothing."""
        return self._repeats

    def to_dict(self) -> Dict[str, Any]:
        """Return the book as plain data."""
        return {
            "simulated": True,
            "reminders": [reminder.to_dict() for reminder in self.reminders()],
            "log": [change.to_dict() for change in self._log],
            "repeats_ignored": self._repeats,
        }


# --- drafts ----------------------------------------------------------------

_KEY_LENGTH = 32


@dataclass(frozen=True)
class Draft:
    """A message prepared for a person to review. It is never sent.

    Every field is made safe as the draft is built, so text copied from a
    record cannot carry control characters into a terminal or a mailbox.
    """

    org: str
    task: str
    kind: str
    recipient: str
    subject: str
    body: str

    def __post_init__(self) -> None:
        for name in ("org", "task", "kind", "recipient", "subject"):
            object.__setattr__(self, name, clean(getattr(self, name)))
        object.__setattr__(self, "body", clean_block(self.body))

    @property
    def content_hash(self) -> str:
        """A digest of the wording alone."""
        wording = json.dumps([self.subject, self.body], ensure_ascii=True)
        return hashlib.sha256(wording.encode("ascii")).hexdigest()

    @property
    def key(self) -> str:
        """The idempotency key: the same draft always maps to the same key.

        The parts are JSON-encoded before hashing so that no choice of field
        values can make two different drafts spell the same input.
        """
        identity = json.dumps(
            [self.org, self.task, self.kind, self.recipient, self.content_hash],
            ensure_ascii=True,
        )
        return hashlib.sha256(identity.encode("ascii")).hexdigest()[:_KEY_LENGTH]

    def to_dict(self) -> Dict[str, Any]:
        """Return the draft as plain data."""
        return {
            "key": self.key,
            "org": self.org,
            "task": self.task,
            "kind": self.kind,
            "recipient": self.recipient,
            "subject": self.subject,
            "body": self.body,
            "status": "held",
            "sent": False,
        }


def _scope(org: str, task: str) -> Tuple[str, str]:
    """An organisation and task as a held draft stores them: cleaned the same way.

    A draft cleans its fields as it is built, so a raw id with a control
    character or past the length cap must be cleaned before it is compared.
    """
    return clean(org), clean(task)


class Outbox:
    """Drafts held for review. There is deliberately no way to send one."""

    __slots__ = ("_held", "_repeats")

    def __init__(self) -> None:
        self._held: Dict[str, Draft] = {}
        self._repeats = 0

    def hold(self, draft: Draft) -> bool:
        """Hold a draft; return ``False`` when an identical one is already held."""
        key = draft.key
        if key in self._held:
            self._repeats += 1
            return False
        self._held[key] = draft
        return True

    def settle(self, org: str, task: str, drafts: Iterable[Draft]) -> Dict[str, int]:
        """Make the drafts held for one task exactly ``drafts``.

        Drafts already held stay as they are, new ones are added and those no
        longer called for are withdrawn unsent. Settling the same drafts again
        therefore changes nothing.
        """
        scope = _scope(org, task)
        wanted = {draft.key: draft for draft in drafts if (draft.org, draft.task) == scope}
        stale = [
            key
            for key, draft in self._held.items()
            if (draft.org, draft.task) == scope and key not in wanted
        ]
        for key in stale:
            del self._held[key]
        added = sum(1 for draft in wanted.values() if self.hold(draft))
        return {"added": added, "kept": len(wanted) - added, "withdrawn": len(stale)}

    def held(self, org: Optional[str] = None, task: Optional[str] = None) -> List[Draft]:
        """Return the held drafts, optionally of one organisation or task."""
        org = None if org is None else clean(org)
        task = None if task is None else clean(task)
        return [
            draft
            for draft in self._held.values()
            if (org is None or draft.org == org) and (task is None or draft.task == task)
        ]

    def held_count(self, org: Optional[str] = None, task: Optional[str] = None) -> int:
        """Return how many drafts are held."""
        return len(self.held(org, task))

    @property
    def never_sent(self) -> bool:
        """Always true: the outbox has no dispatch path."""
        return True

    @property
    def sent_count(self) -> int:
        """Always zero, for the same reason."""
        return 0

    @property
    def repeats(self) -> int:
        """How many times an already held draft was offered again."""
        return self._repeats

    def to_dict(self) -> Dict[str, Any]:
        """Return the outbox as plain data."""
        return {
            "simulated": True,
            "never_sent": self.never_sent,
            "sent": self.sent_count,
            "held": [draft.to_dict() for draft in self._held.values()],
            "repeats_ignored": self._repeats,
        }
