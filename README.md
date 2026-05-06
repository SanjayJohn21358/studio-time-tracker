# studio-time-tracker

A small Streamlit app that turns a shared Google Calendar of studio bookings
into a "did we cover the rent this month?" report.

It pulls every event in a date range, parses each title into
`<person abbreviation> <project name> [hold]`, computes per-person earnings
using configurable hourly rates, ranks who needs more hours to hit their
equal share of rent, and optionally appends the report as a new tab to an
existing Google Sheets workbook.

Built to deploy on [Streamlit Community Cloud](https://streamlit.io/cloud).

## Quick demo of title parsing

| Calendar title | Person | Project | Status |
|---|---|---|---|
| `CM Seal Party` (past) | Chris McGrew | Seal Party | DONE |
| `CM Seal Party hold` (past) | Chris McGrew | Seal Party | DONE |
| `CM Seal Party hold` (future) | Chris McGrew | Seal Party | PENDING (not counted) |
| `CM Tour Boston` | - | - | Skipped (tour) |
| `Chris session` | - | - | Skipped (no mapping for "Chris") |

Add new abbreviations by editing [`config.yaml`](config.yaml).

## Local setup

1. Clone the repo.
2. Create a virtualenv and install deps:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Create your local secrets file:
   ```bash
   cp .streamlit/secrets.toml.example .streamlit/secrets.toml
   ```
   Then fill in `calendar_id`, `sheet_id`, and the `[gcp_service_account]`
   table (see "Google setup" below).
4. Edit [`config.yaml`](config.yaml) - set `rent_total` and add a person:
   ```yaml
   rent_total: 2000
   default_hourly_rate: 35
   people:
     CM:
       full_name: "Chris McGrew"
       hourly_rate: 35
   ```
5. Run the app:
   ```bash
   streamlit run app.py
   ```

## Google setup (one-time)

You need a Google Cloud service account with read access to the studio
Calendar and edit access to the target Google Sheets workbook.

1. Open [console.cloud.google.com](https://console.cloud.google.com), create a
   new project (or pick an existing one).
2. Under **APIs & Services -> Library**, enable:
   - **Google Calendar API**
   - **Google Sheets API**
   - **Google Drive API** (gspread needs this to open workbooks by id)
3. **APIs & Services -> Credentials -> Create credentials -> Service account**.
   Give it a name like `studio-tracker`. Skip the optional role grants.
4. Open the new service account, go to the **Keys** tab,
   **Add key -> Create new key -> JSON**. Download the file.
5. Open the downloaded JSON. Each top-level field maps directly to a key under
   `[gcp_service_account]` in `secrets.toml` (see
   [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example)).
   The `private_key` value must keep its `\n` escapes intact.
6. **Share the studio Calendar with the service account email**:
   Google Calendar -> Settings -> *(your studio calendar)* -> Share with specific
   people -> Add the service account's `client_email` with **See all event
   details** permission.
7. **Share the target Google Sheets workbook**: open the workbook -> Share ->
   add the same `client_email` with **Editor** access.
8. Find the IDs:
   - **calendar_id**: Calendar Settings -> Integrate calendar -> Calendar ID
     (looks like `...@group.calendar.google.com`).
   - **sheet_id**: from the workbook URL,
     `https://docs.google.com/spreadsheets/d/<sheet_id>/edit`.

## Deploy to Streamlit Community Cloud

1. Push this repo to GitHub.
2. Go to [share.streamlit.io](https://share.streamlit.io), **New app**, point
   it at your repo, branch, and `app.py`.
3. Open the deployed app's settings -> **Secrets**, paste the contents of your
   local `.streamlit/secrets.toml` (TOML format - the same file).
4. Save. The app reboots and is ready.

To edit rates, abbreviations, or rent target in production, edit
[`config.yaml`](config.yaml), commit, and push - Streamlit Community Cloud
redeploys automatically.

## Project layout

```
app.py                         # Streamlit entrypoint
config.yaml                    # rent, rates, abbreviation -> person mapping
src/config.py                  # config + secrets loader -> typed Config
src/calendar_client.py         # service-account Google Calendar client
src/event_parser.py            # title parsing rules (tour, hold, abbreviations)
src/aggregator.py              # per-person totals + priority + DataFrame builders
src/sheets_writer.py           # append a new worksheet tab to a workbook
.streamlit/secrets.toml.example
requirements.txt
```

## Title parsing rules (full spec)

Applied in this order to each event's title (case-insensitive throughout):

1. Skip if the title contains the standalone word `tour`.
2. Skip if the event is all-day.
3. Strip the standalone word `hold` from the title; remember it was present.
4. Take the first whitespace-separated token as the person abbreviation. Look
   it up in `config.yaml`'s `people` mapping. No match -> skip.
5. The remaining tokens are the project name. Empty -> skip.
6. Status:
   - No `hold` token -> **DONE** (counted toward earnings).
   - `hold` + event end is in the past -> **DONE** (deposit moot, gig happened).
   - `hold` + event end is in the future -> **PENDING** (shown but not counted).

## Priority logic

```
share_per_person = rent_total / number_of_configured_people
gap              = share_per_person - earned_this_period
priority         = sort by gap descending  # largest unmet gap = priority 1
```

People appear in the per-person table in priority order so a glance tells
you who most needs more sessions to cover their share.

## License

See [LICENSE](LICENSE).
