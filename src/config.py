"""Config loading.

Two sources are merged into a single ``Config`` object:

* ``config.yaml`` at the repo root - safe to commit. Holds rent target,
  hourly rates, and the abbreviation -> person mapping.
* Streamlit secrets - never committed. Holds the service account JSON,
  calendar id, and target sheet id.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

import yaml


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


@dataclass(frozen=True)
class Person:
    abbreviation: str
    full_name: str
    hourly_rate: float


@dataclass(frozen=True)
class Config:
    rent_total: float
    default_hourly_rate: float
    people: dict[str, Person] = field(default_factory=dict)
    calendar_id: str = ""
    sheet_id: str = ""
    service_account_info: dict[str, Any] = field(default_factory=dict)

    def lookup_person(self, token: str) -> Person | None:
        """Case-insensitive lookup by abbreviation."""
        if not token:
            return None
        return self.people.get(token.upper())

    def with_overrides(
        self,
        *,
        rent_total: float | None = None,
        rates: Mapping[str, float] | None = None,
    ) -> "Config":
        """Return a copy of this config with rent and/or per-person rates replaced.

        Used by the Streamlit UI so the user can tweak rent and hourly rates
        live without editing config.yaml.
        """
        new_people = self.people
        if rates:
            new_people = {
                abbr: replace(p, hourly_rate=float(rates.get(abbr, p.hourly_rate)))
                for abbr, p in self.people.items()
            }
        new_rent = self.rent_total if rent_total is None else float(rent_total)
        return replace(self, rent_total=new_rent, people=new_people)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Could not find config file at {path}. "
            "Copy config.yaml.example or create one."
        )
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a YAML mapping at the top level.")
    return data


def _build_people(raw: Mapping[str, Any], default_rate: float) -> dict[str, Person]:
    people: dict[str, Person] = {}
    for key, value in raw.items():
        if not isinstance(value, Mapping):
            raise ValueError(
                f"people.{key} must be a mapping with 'full_name' (and optional 'hourly_rate')."
            )
        full_name = value.get("full_name")
        if not full_name:
            raise ValueError(f"people.{key}.full_name is required.")
        rate = float(value.get("hourly_rate", default_rate))
        people[str(key).upper()] = Person(
            abbreviation=str(key).upper(),
            full_name=str(full_name),
            hourly_rate=rate,
        )
    return people


def load_config(
    secrets: Mapping[str, Any] | None = None,
    yaml_path: Path | str | None = None,
) -> Config:
    """Load and validate config.

    Parameters
    ----------
    secrets:
        A mapping behaving like ``st.secrets``. Pass ``st.secrets`` from the
        Streamlit app. ``None`` is allowed (useful for offline testing of
        parsing/aggregation logic) but the resulting config will not be able
        to reach Google APIs.
    yaml_path:
        Override the default ``config.yaml`` path (mostly for tests).
    """
    path = Path(yaml_path) if yaml_path else DEFAULT_CONFIG_PATH
    raw = _load_yaml(path)

    rent_total = float(raw.get("rent_total", 0))
    if rent_total <= 0:
        raise ValueError("config.yaml: rent_total must be a positive number.")
    default_rate = float(raw.get("default_hourly_rate", 0))
    if default_rate <= 0:
        raise ValueError("config.yaml: default_hourly_rate must be a positive number.")

    people = _build_people(raw.get("people") or {}, default_rate)
    if not people:
        raise ValueError(
            "config.yaml: at least one person must be defined under 'people'."
        )

    calendar_id = ""
    sheet_id = ""
    sa_info: dict[str, Any] = {}
    if secrets is not None:
        calendar_id = str(secrets.get("calendar_id", "") or "")
        sheet_id = str(secrets.get("sheet_id", "") or "")
        sa = secrets.get("gcp_service_account")
        if sa is not None:
            sa_info = dict(sa)

    return Config(
        rent_total=rent_total,
        default_hourly_rate=default_rate,
        people=people,
        calendar_id=calendar_id,
        sheet_id=sheet_id,
        service_account_info=sa_info,
    )
