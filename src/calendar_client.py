"""Google Calendar client backed by a service account.

The service account JSON lives in ``st.secrets["gcp_service_account"]`` and is
passed in via ``Config.service_account_info``. The studio Calendar must be
shared with the service account's ``client_email`` (read access is enough).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build

CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


@dataclass(frozen=True)
class CalendarEvent:
    """A flattened, timezone-aware view of a Google Calendar event."""

    event_id: str
    summary: str
    start: datetime
    end: datetime
    is_all_day: bool
    html_link: str
    raw: dict[str, Any]

    @property
    def duration_hours(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds() / 3600.0)


def _build_service(service_account_info: dict[str, Any]):
    if not service_account_info:
        raise RuntimeError(
            "Missing service account credentials. Add them under "
            "[gcp_service_account] in .streamlit/secrets.toml."
        )
    creds = service_account.Credentials.from_service_account_info(
        service_account_info, scopes=CALENDAR_SCOPES
    )
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def _parse_event_dt(field: dict[str, Any]) -> tuple[datetime, bool]:
    """Return (datetime, is_all_day). All-day events use the 'date' field."""
    if "dateTime" in field:
        # dateTime is RFC3339, may include offset. fromisoformat handles +00:00.
        raw = field["dateTime"].replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt, False
    # All-day event: 'date' is YYYY-MM-DD; treat as UTC midnight.
    raw = field["date"]
    dt = datetime.fromisoformat(raw).replace(tzinfo=timezone.utc)
    return dt, True


def list_events(
    calendar_id: str,
    start: datetime,
    end: datetime,
    service_account_info: dict[str, Any],
) -> list[CalendarEvent]:
    """List events in [start, end). Recurring events are expanded.

    ``start`` and ``end`` should be timezone-aware. Naive datetimes are
    interpreted as UTC.
    """
    if not calendar_id:
        raise RuntimeError(
            "Missing calendar_id. Set it in .streamlit/secrets.toml."
        )
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    service = _build_service(service_account_info)

    events: list[CalendarEvent] = []
    page_token: str | None = None
    while True:
        resp = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=start.isoformat(),
                timeMax=end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=2500,
                pageToken=page_token,
            )
            .execute()
        )
        for item in resp.get("items", []):
            if item.get("status") == "cancelled":
                continue
            try:
                start_dt, start_all_day = _parse_event_dt(item["start"])
                end_dt, end_all_day = _parse_event_dt(item["end"])
            except KeyError:
                # Defensive: skip malformed events.
                continue
            events.append(
                CalendarEvent(
                    event_id=item.get("id", ""),
                    summary=item.get("summary", "") or "",
                    start=start_dt,
                    end=end_dt,
                    is_all_day=start_all_day or end_all_day,
                    html_link=item.get("htmlLink", "") or "",
                    raw=item,
                )
            )
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return events
