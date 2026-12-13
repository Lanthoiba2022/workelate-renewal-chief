"""Display wording shared by every command that talks to a person.

Decision codes such as ``request_hold`` are for machines. People read the
labels here, so an explanation, a replay and a reminder describe the same
step in the same words.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from chief import rules
from chief.records import (
    ACCESS_TABLE,
    CHAT_TABLE,
    DOCUMENT_TABLE,
    HANDOFF_TABLE,
    MAIL_TABLE,
    POLICY_TABLE,
    REMINDER_TABLE,
    SIGNOFF_TABLE,
    STAFF_TABLE,
    TASK_TABLE,
)

__all__ = ["ACTION_LABELS", "REMINDER_LABELS", "TABLE_NOUNS", "action_label", "plural", "record_ref"]

ACTION_LABELS: Mapping[str, str] = MappingProxyType(
    {
        rules.CLOSED: "Reservation complete",
        rules.ESCALATE: "Escalate the missed window",
        rules.PAUSE_CONTACT: "Resolve the VP's pause",
        rules.REVIEW_PRICE: "Review the approved price",
        rules.REQUEST_HOLD: "Request a capacity-only hold",
    }
)

REMINDER_LABELS: Mapping[str, str] = MappingProxyType(
    {
        rules.CREATE: "create a reminder",
        rules.KEEP: "keep the reminder",
        rules.REPLACE: "update the reminder",
        rules.CANCEL: "cancel the reminder",
        rules.NO_REMINDER: "no reminder",
    }
)

# Singular nouns for a record of each table, as a reader would name it.
TABLE_NOUNS: Mapping[str, str] = MappingProxyType(
    {
        ACCESS_TABLE: "access grant",
        CHAT_TABLE: "chat message",
        DOCUMENT_TABLE: "document",
        HANDOFF_TABLE: "handoff",
        MAIL_TABLE: "mail",
        POLICY_TABLE: "policy",
        REMINDER_TABLE: "reminder",
        SIGNOFF_TABLE: "sign-off",
        STAFF_TABLE: "staff record",
        TASK_TABLE: "task",
    }
)


def action_label(action: str) -> str:
    """Human label for an action code; an unknown code is shown as it is."""
    return ACTION_LABELS.get(action, action)


def plural(count: int, singular: str, many: str = "") -> str:
    """``1 record`` or ``3 records``; ``many`` overrides the regular plural."""
    word = singular if count == 1 else (many or f"{singular}s")
    return f"{count} {word}"


def record_ref(table: str, record_id: str) -> str:
    """Name a record for a reader, for example ``sign-off x31a1fa36f089``."""
    return f"{TABLE_NOUNS.get(table, table)} {record_id}"
