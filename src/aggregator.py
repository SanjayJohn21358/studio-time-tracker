"""Aggregate parsed sessions into report-ready tables.

Two outputs:

* ``per_person_summary``: one row per configured person, with hours, $earned,
  the equal share of rent, the gap to that share, status, and a priority rank
  (1 = needs the most additional hours).
* ``itemized_sessions``: one row per parsed session, sorted by start time.

Both are returned as ``pandas.DataFrame`` so the same data drives the UI and
the Google Sheets export.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from src.config import Config
from src.event_parser import ParsedSession, SessionStatus, SkippedEvent


@dataclass(frozen=True)
class ReportTotals:
    """Top-line numbers used by the UI banner / progress bar."""

    rent_total: float
    total_earned: float
    total_pending: float
    total_hours: float
    share_per_person: float
    num_people: int

    @property
    def coverage_ratio(self) -> float:
        if self.rent_total <= 0:
            return 0.0
        return min(self.total_earned / self.rent_total, 1.0)


def per_person_summary(
    sessions: list[ParsedSession],
    config: Config,
) -> pd.DataFrame:
    """Per-person rollup with priority ranking.

    Includes every person from ``config.people`` (even ones with zero hours in
    the period) so a missing-rent gap is always visible.
    """
    share = config.rent_total / max(len(config.people), 1)

    rows: list[dict] = []
    for abbr, person in config.people.items():
        person_sessions = [s for s in sessions if s.person.abbreviation == abbr]
        done_sessions = [s for s in person_sessions if s.status is SessionStatus.DONE]
        pending_sessions = [
            s for s in person_sessions if s.status is SessionStatus.PENDING
        ]

        hours_done = sum(s.hours for s in done_sessions)
        hours_pending = sum(s.hours for s in pending_sessions)
        earned = sum(s.earned for s in done_sessions)
        pending_amt = sum(
            s.hours * s.person.hourly_rate for s in pending_sessions
        )
        gap = share - earned

        rows.append(
            {
                "abbreviation": abbr,
                "name": person.full_name,
                "hourly_rate": person.hourly_rate,
                "hours_done": round(hours_done, 2),
                "hours_pending": round(hours_pending, 2),
                "earned": round(earned, 2),
                "pending_$": round(pending_amt, 2),
                "share": round(share, 2),
                "gap": round(gap, 2),
                "status": "Covered" if gap <= 0 else "Short",
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    # Priority: largest positive gap first; covered people sink to the bottom.
    df = df.sort_values(by=["gap", "name"], ascending=[False, True]).reset_index(
        drop=True
    )
    df.insert(0, "priority", df.index + 1)
    # Covered rows still get a rank but it isn't actionable; mark with "-" if you
    # prefer to hide it. We keep the integer rank so the user can see ordering.
    return df


def itemized_sessions(sessions: list[ParsedSession]) -> pd.DataFrame:
    """One row per session, ready to display or write to Sheets."""
    rows = []
    for s in sorted(sessions, key=lambda x: x.start):
        rows.append(
            {
                "date": s.start.date().isoformat(),
                "start": s.start.strftime("%Y-%m-%d %H:%M"),
                "end": s.end.strftime("%Y-%m-%d %H:%M"),
                "person": s.person.full_name,
                "abbreviation": s.person.abbreviation,
                "project": s.project,
                "hours": round(s.hours, 2),
                "rate": s.person.hourly_rate,
                "amount": round(s.earned, 2),
                "status": s.status.value,
                "raw_title": s.raw_title,
                "link": s.html_link,
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "date",
            "start",
            "end",
            "person",
            "abbreviation",
            "project",
            "hours",
            "rate",
            "amount",
            "status",
            "raw_title",
            "link",
        ],
    )


def skipped_events_df(skipped: list[SkippedEvent]) -> pd.DataFrame:
    rows = []
    for s in skipped:
        rows.append(
            {
                "date": s.start.date().isoformat() if s.start else "",
                "title": s.raw_title,
                "reason": s.reason,
            }
        )
    return pd.DataFrame(rows, columns=["date", "title", "reason"])


def compute_totals(
    sessions: list[ParsedSession],
    config: Config,
) -> ReportTotals:
    done = [s for s in sessions if s.status is SessionStatus.DONE]
    pending = [s for s in sessions if s.status is SessionStatus.PENDING]
    num_people = max(len(config.people), 1)
    return ReportTotals(
        rent_total=config.rent_total,
        total_earned=round(sum(s.earned for s in done), 2),
        total_pending=round(
            sum(s.hours * s.person.hourly_rate for s in pending), 2
        ),
        total_hours=round(sum(s.hours for s in sessions), 2),
        share_per_person=round(config.rent_total / num_people, 2),
        num_people=num_people,
    )
