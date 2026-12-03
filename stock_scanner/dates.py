"""Shared default cutoff for market-data updates and calculation."""
from datetime import date, datetime, timedelta

from .refresh_state import SHANGHAI


def default_end_date(now: datetime | None = None) -> date:
    """Use yesterday in Shanghai; explicit end dates remain caller-controlled."""
    local_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    return local_now.date() - timedelta(days=1)
