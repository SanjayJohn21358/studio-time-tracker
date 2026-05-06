"""Turn a raw Google Calendar event into a ``ParsedSession`` or skip reason.

Title rules (applied in order, all case-insensitive):

1. Skip if the title contains the standalone word ``tour``.
2. Skip if the event is all-day.
3. Strip ``hold`` token; remember whether it was present.
4. First whitespace-separated token = person abbreviation. Look up in config.
   No match -> skip ("no person mapping").
5. Remaining tokens (joined) = project name. Empty -> skip ("no project name").
6. Status:
   - no ``hold`` token -> ``DONE``
   - ``hold`` + event end is in the past -> ``DONE``
   - ``hold`` + event end is in the future -> ``PENDING`` (not counted as earned)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from src.calendar_client import CalendarEvent
from src.config import Config, Person


class SessionStatus(str, Enum):
    DONE = "DONE"
    PENDING = "PENDING"


@dataclass(frozen=True)
class ParsedSession:
    event_id: str
    person: Person
    project: str
    start: datetime
    end: datetime
    hours: float
    status: SessionStatus
    is_hold: bool
    raw_title: str
    html_link: str = ""

    @property
    def earned(self) -> float:
        """Dollar amount counted toward this person's share. PENDING earns 0."""
        if self.status is SessionStatus.DONE:
            return self.hours * self.person.hourly_rate
        return 0.0


@dataclass(frozen=True)
class SkippedEvent:
    event_id: str
    raw_title: str
    start: datetime | None
    reason: str
    html_link: str = ""


_TOUR_RE = re.compile(r"\btour\b", re.IGNORECASE)
_HOLD_RE = re.compile(r"\bhold\b", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_DASH_ONLY_RE = re.compile(r"^-+$")


def parse_event(
    event: CalendarEvent,
    config: Config,
    now: datetime | None = None,
) -> ParsedSession | SkippedEvent:
    """Parse a single calendar event."""
    title = (event.summary or "").strip()

    def _skip(reason: str) -> SkippedEvent:
        return SkippedEvent(
            event_id=event.event_id,
            raw_title=event.summary,
            start=event.start,
            reason=reason,
            html_link=event.html_link,
        )

    if not title:
        return _skip("empty title")

    if _TOUR_RE.search(title):
        return _skip("tour")

    if event.is_all_day:
        return _skip("all-day event")

    cleaned, is_hold = _strip_hold(title)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return _skip("title only contains 'hold'")

    tokens = cleaned.split(" ")
    person = config.lookup_person(tokens[0])
    if person is None:
        return _skip(f"no mapping for abbreviation '{tokens[0]}'")

    project = _clean_project_tokens(tokens[1:])
    if not project:
        return _skip("no project name")

    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    if is_hold and event.end > now:
        status = SessionStatus.PENDING
    else:
        status = SessionStatus.DONE

    return ParsedSession(
        event_id=event.event_id,
        person=person,
        project=project,
        start=event.start,
        end=event.end,
        hours=event.duration_hours,
        status=status,
        is_hold=is_hold,
        raw_title=event.summary,
        html_link=event.html_link,
    )


def _strip_hold(title: str) -> tuple[str, bool]:
    """Remove ``hold`` (whole word) from the title; report whether it was found."""
    new_title, count = _HOLD_RE.subn("", title)
    return new_title, count > 0


def _clean_project_tokens(tokens: list[str]) -> str:
    """Drop separator dashes (e.g. ``CM - Seal Party`` -> ``Seal Party``).

    A token consisting of only ``-`` characters is removed entirely; any
    remaining token gets leading/trailing dashes trimmed. Hyphenated words
    inside a token (e.g. ``follow-up``) are left alone.
    """
    cleaned: list[str] = []
    for tok in tokens:
        if _DASH_ONLY_RE.fullmatch(tok):
            continue
        tok = tok.strip("-")
        if tok:
            cleaned.append(tok)
    return " ".join(cleaned)


def parse_events(
    events: list[CalendarEvent],
    config: Config,
    now: datetime | None = None,
) -> tuple[list[ParsedSession], list[SkippedEvent]]:
    """Run ``parse_event`` over a list and split the two result types."""
    sessions: list[ParsedSession] = []
    skipped: list[SkippedEvent] = []
    for event in events:
        result = parse_event(event, config, now=now)
        if isinstance(result, ParsedSession):
            sessions.append(result)
        else:
            skipped.append(result)
    return sessions, skipped
