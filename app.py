"""Studio Time Tracker - Streamlit entrypoint.

Run locally with::

    streamlit run app.py

Workflow:

1. Load ``config.yaml`` (rent, abbreviations, default rates) and
   ``st.secrets`` (service account, calendar id, sheet id).
2. Sidebar lets you adjust rent and each person's hourly rate live, plus pick
   a date range.
3. "Generate report" fetches raw events from Google Calendar and caches them
   in session state. After that, tweaking rates/rent re-aggregates without
   re-fetching.
4. "Write to Google Sheets" appends the current view as a new tab.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

import pandas as pd
import streamlit as st
from dateutil.relativedelta import relativedelta

from src.aggregator import (
    ReportTotals,
    compute_totals,
    itemized_sessions,
    per_person_summary,
    skipped_events_df,
)
from src.calendar_client import CalendarEvent, list_events
from src.config import Config, load_config
from src.event_parser import parse_events
from src.sheets_writer import build_sheet_tab_name, write_report


st.set_page_config(
    page_title="Studio Time Tracker",
    page_icon="🎚️",
    layout="wide",
)


@dataclass
class ReportBundle:
    summary_df: pd.DataFrame
    itemized_df: pd.DataFrame
    skipped_df: pd.DataFrame
    totals: ReportTotals
    start: date
    end: date


def _previous_month_range(today: date | None = None) -> tuple[date, date]:
    today = today or date.today()
    first_of_this_month = today.replace(day=1)
    last_of_prev = first_of_this_month - timedelta(days=1)
    first_of_prev = last_of_prev.replace(day=1)
    return first_of_prev, last_of_prev


def _load_config_or_stop() -> Config:
    try:
        return load_config(secrets=st.secrets)
    except FileNotFoundError as e:
        st.error(str(e))
        st.stop()
    except ValueError as e:
        st.error(f"Config error: {e}")
        st.stop()


def _seed_session_state(base_config: Config) -> None:
    """Initialize sidebar widget defaults once per session.

    Each widget uses ``st.session_state`` for its value via ``key=``; we seed
    those keys here so every widget has a sensible default the first time it
    renders. After that, user edits are preserved automatically.
    """
    if "rent_total" not in st.session_state:
        st.session_state["rent_total"] = float(base_config.rent_total)
    for abbr, person in base_config.people.items():
        st.session_state.setdefault(f"rate_{abbr}", float(person.hourly_rate))


def _render_sidebar(base_config: Config) -> tuple[date, date, bool, Config]:
    st.sidebar.title("Studio Time Tracker")
    st.sidebar.caption(
        "Pull bookings from Google Calendar and rank who needs more hours."
    )

    default_start, default_end = _previous_month_range()
    today = date.today()

    quick = st.sidebar.radio(
        "Range preset",
        options=["Previous month", "Current month", "Custom"],
        index=0,
    )
    if quick == "Previous month":
        start_default, end_default = default_start, default_end
    elif quick == "Current month":
        start_default = today.replace(day=1)
        end_default = (start_default + relativedelta(months=1)) - timedelta(days=1)
    else:
        start_default, end_default = default_start, default_end

    start = st.sidebar.date_input("Start", value=start_default, key=f"start_{quick}")
    end = st.sidebar.date_input("End", value=end_default, key=f"end_{quick}")

    st.sidebar.divider()
    st.sidebar.subheader("Rent")
    st.sidebar.number_input(
        "Monthly rent target ($)",
        min_value=0.0,
        step=50.0,
        key="rent_total",
        help="Default comes from config.yaml. Edits stay in this session only.",
    )

    st.sidebar.subheader("Hourly rates")
    if not base_config.people:
        st.sidebar.warning("No people configured. Edit config.yaml.")
    else:
        st.sidebar.caption(
            "Default rates come from config.yaml. Edits stay in this session "
            "and re-compute totals immediately."
        )
        for abbr, person in base_config.people.items():
            st.sidebar.number_input(
                f"{person.full_name} ({abbr})",
                min_value=0.0,
                step=1.0,
                key=f"rate_{abbr}",
            )

    st.sidebar.divider()
    generate = st.sidebar.button(
        "Generate report", type="primary", use_container_width=True
    )

    rates = {
        abbr: float(st.session_state.get(f"rate_{abbr}", p.hourly_rate))
        for abbr, p in base_config.people.items()
    }
    effective_config = base_config.with_overrides(
        rent_total=float(st.session_state["rent_total"]),
        rates=rates,
    )
    return start, end, generate, effective_config


def _totals_block(totals: ReportTotals) -> list[list[object]]:
    return [
        ["Rent target", totals.rent_total],
        ["People", totals.num_people],
        ["Equal share per person", totals.share_per_person],
        ["Total earned (DONE)", totals.total_earned],
        ["Pending (HOLD, future)", totals.total_pending],
        ["Total hours", totals.total_hours],
        ["Coverage", f"{totals.coverage_ratio * 100:.1f}%"],
    ]


def _fetch_events(
    config: Config, start: date, end: date
) -> list[CalendarEvent]:
    start_dt = datetime.combine(start, time.min, tzinfo=timezone.utc)
    # end is inclusive in the UI; calendar API uses exclusive timeMax.
    end_dt = datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return list_events(
        calendar_id=config.calendar_id,
        start=start_dt,
        end=end_dt,
        service_account_info=config.service_account_info,
    )


def _build_report(
    config: Config,
    events: list[CalendarEvent],
    start: date,
    end: date,
) -> ReportBundle:
    sessions, skipped = parse_events(events, config)
    return ReportBundle(
        summary_df=per_person_summary(sessions, config),
        itemized_df=itemized_sessions(sessions),
        skipped_df=skipped_events_df(skipped),
        totals=compute_totals(sessions, config),
        start=start,
        end=end,
    )


def _render_report(bundle: ReportBundle) -> None:
    totals = bundle.totals

    st.subheader(
        f"Report: {bundle.start.isoformat()} - {bundle.end.isoformat()}"
    )

    cols = st.columns(4)
    cols[0].metric("Total earned", f"${totals.total_earned:,.2f}")
    cols[1].metric("Rent target", f"${totals.rent_total:,.2f}")
    delta = totals.total_earned - totals.rent_total
    cols[2].metric(
        "Gap to rent",
        f"${max(totals.rent_total - totals.total_earned, 0):,.2f}",
        delta=f"{delta:+,.2f}",
    )
    cols[3].metric(
        "Pending (hold, future)", f"${totals.total_pending:,.2f}"
    )

    st.progress(
        totals.coverage_ratio,
        text=f"{totals.coverage_ratio * 100:.1f}% of rent covered",
    )

    st.markdown("### Per-person summary (priority order)")
    if bundle.summary_df.empty:
        st.info("No people configured. Edit config.yaml.")
    else:
        st.dataframe(
            bundle.summary_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "earned": st.column_config.NumberColumn("Earned", format="$%.2f"),
                "pending_$": st.column_config.NumberColumn(
                    "Pending $", format="$%.2f"
                ),
                "share": st.column_config.NumberColumn("Share", format="$%.2f"),
                "gap": st.column_config.NumberColumn("Gap", format="$%.2f"),
                "hourly_rate": st.column_config.NumberColumn(
                    "Rate", format="$%.2f"
                ),
            },
        )

    st.markdown("### Itemized sessions")
    if bundle.itemized_df.empty:
        st.info("No countable sessions in this range.")
    else:
        st.dataframe(
            bundle.itemized_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "amount": st.column_config.NumberColumn("Amount", format="$%.2f"),
                "rate": st.column_config.NumberColumn("Rate", format="$%.2f"),
                "link": st.column_config.LinkColumn(
                    "Calendar",
                    display_text="Open",
                    help="Open this event in Google Calendar.",
                ),
            },
        )

    with st.expander(
        f"Skipped events ({len(bundle.skipped_df)})", expanded=False
    ):
        if bundle.skipped_df.empty:
            st.write("Nothing skipped.")
        else:
            st.dataframe(
                bundle.skipped_df,
                use_container_width=True,
                hide_index=True,
            )


def _render_write_button(config: Config, bundle: ReportBundle) -> None:
    st.markdown("### Export")
    if not config.sheet_id:
        st.warning(
            "No `sheet_id` configured in secrets - cannot write to Google Sheets."
        )
        return

    tab_name = build_sheet_tab_name(bundle.start, bundle.end)
    if st.button(
        f"Write report to Google Sheets (new tab: {tab_name})",
        use_container_width=True,
    ):
        with st.spinner("Writing to Google Sheets..."):
            try:
                url = write_report(
                    sheet_id=config.sheet_id,
                    service_account_info=config.service_account_info,
                    tab_name=tab_name,
                    summary_df=bundle.summary_df,
                    itemized_df=bundle.itemized_df,
                    skipped_df=bundle.skipped_df,
                    totals_block=_totals_block(bundle.totals),
                )
            except Exception as e:  # surface the error to the user
                st.error(f"Failed to write to Sheets: {e}")
                return
        st.success("Report written.")
        st.markdown(f"[Open the new tab in Google Sheets]({url})")


def main() -> None:
    base_config = _load_config_or_stop()
    _seed_session_state(base_config)

    start, end, generate, config = _render_sidebar(base_config)

    if generate:
        if start > end:
            st.error("Start date must be on or before end date.")
            st.stop()
        with st.spinner("Reading Google Calendar..."):
            try:
                events = _fetch_events(config, start, end)
            except Exception as e:
                st.error(f"Failed to fetch events: {e}")
                st.stop()
        st.session_state["events"] = events
        st.session_state["events_range"] = (start, end)

    events: list[CalendarEvent] | None = st.session_state.get("events")
    if events is None:
        st.info(
            "Pick a date range and click **Generate report** in the sidebar. "
            "Once generated, you can tweak rent and hourly rates live."
        )
        return

    range_start, range_end = st.session_state.get(
        "events_range", (start, end)
    )
    bundle = _build_report(config, events, range_start, range_end)
    _render_report(bundle)
    _render_write_button(config, bundle)


if __name__ == "__main__":
    main()
