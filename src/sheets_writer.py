"""Append a new tab to the configured Google Sheets workbook.

The same service account used for Calendar is reused, scoped to Sheets +
Drive (Drive scope is needed by ``gspread`` to open the workbook by key).
The target workbook must be shared with the service account's
``client_email`` with Editor access.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import gspread
import pandas as pd
from google.oauth2 import service_account

SHEETS_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _client(service_account_info: dict[str, Any]) -> gspread.Client:
    if not service_account_info:
        raise RuntimeError(
            "Missing service account credentials. Add them under "
            "[gcp_service_account] in .streamlit/secrets.toml."
        )
    creds = service_account.Credentials.from_service_account_info(
        service_account_info, scopes=SHEETS_SCOPES
    )
    return gspread.authorize(creds)


def _df_to_rows(df: pd.DataFrame) -> list[list[Any]]:
    """Convert a DataFrame to a header + body row list, JSON-safe.

    Any column named ``link`` is rewritten to a Sheets ``=HYPERLINK`` formula
    so the cell renders as a clickable "Open" link.
    """
    if df.empty:
        return [list(df.columns)]
    df = df.copy()
    if "link" in df.columns:
        df["link"] = df["link"].apply(_to_hyperlink_formula)
    body = df.astype(object).where(pd.notna(df), "").values.tolist()
    return [list(df.columns)] + body


def _to_hyperlink_formula(url: object) -> str:
    if not isinstance(url, str) or not url:
        return ""
    safe = url.replace('"', '""')
    return f'=HYPERLINK("{safe}","Open")'


def build_sheet_tab_name(start: date, end: date) -> str:
    """e.g. 2026-04-01_to_2026-04-30 - safe for Sheets tab names."""
    return f"{start.isoformat()}_to_{end.isoformat()}"


def write_report(
    sheet_id: str,
    service_account_info: dict[str, Any],
    *,
    tab_name: str,
    summary_df: pd.DataFrame,
    itemized_df: pd.DataFrame,
    skipped_df: pd.DataFrame | None,
    totals_block: list[list[Any]],
) -> str:
    """Create a new worksheet in the workbook and write the three sections.

    Returns the URL of the newly created tab.
    """
    if not sheet_id:
        raise RuntimeError("Missing sheet_id. Set it in .streamlit/secrets.toml.")

    client = _client(service_account_info)
    workbook = client.open_by_key(sheet_id)

    # Avoid name collision: append a numeric suffix if needed.
    final_name = tab_name
    existing = {ws.title for ws in workbook.worksheets()}
    suffix = 2
    while final_name in existing:
        final_name = f"{tab_name} ({suffix})"
        suffix += 1

    # Compute a row count generous enough to fit everything.
    rows_needed = (
        4  # header + totals header + spacer
        + len(totals_block)
        + 2
        + (len(summary_df) + 2)
        + 2
        + (len(itemized_df) + 2)
        + 2
        + (len(skipped_df) + 2 if skipped_df is not None else 0)
    )
    ws = workbook.add_worksheet(
        title=final_name, rows=max(rows_needed, 100), cols=20
    )

    payload: list[list[Any]] = []
    payload.append([f"Studio Time Tracker - {tab_name}"])
    payload.append([])

    payload.append(["Totals"])
    payload.extend(totals_block)
    payload.append([])

    payload.append(["Per-person summary"])
    payload.extend(_df_to_rows(summary_df))
    payload.append([])

    payload.append(["Itemized sessions"])
    payload.extend(_df_to_rows(itemized_df))
    payload.append([])

    if skipped_df is not None and not skipped_df.empty:
        payload.append(["Skipped events"])
        payload.extend(_df_to_rows(skipped_df))

    ws.update(values=payload, range_name="A1", value_input_option="USER_ENTERED")

    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit#gid={ws.id}"
