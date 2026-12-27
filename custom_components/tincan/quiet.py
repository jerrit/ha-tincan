"""Quiet mode helpers shared by buttons and services."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util


def tomorrow_midnight(tz_name: str | None = None) -> datetime:
    """Return the next local midnight (the app's 'Until tomorrow' is midnight).

    Uses the Tin Can account time zone when known, otherwise Home Assistant's.
    """
    tz = dt_util.get_time_zone(tz_name) if tz_name else None
    now = dt_util.now(tz) if tz else dt_util.now()
    tomorrow = (now + timedelta(days=1)).date()
    return datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=now.tzinfo)


def in_minutes(minutes: float) -> datetime:
    """Return a UTC datetime ``minutes`` from now."""
    return dt_util.utcnow() + timedelta(minutes=minutes)
