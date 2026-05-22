from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo


EASTERN_TZ = ZoneInfo("America/New_York")
UTC_TZ = timezone.utc


def _parse_datetime(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        text = str(value).strip()
        if not text or text.lower() in {"none", "nan", "nat"}:
            return None
        text = text.replace("Z", "+00:00")
        for parser in (
            lambda raw: datetime.fromisoformat(raw),
            lambda raw: datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S"),
            lambda raw: datetime.strptime(raw[:10], "%Y-%m-%d"),
            lambda raw: datetime.strptime(raw[:10], "%Y/%m/%d"),
            lambda raw: datetime.strptime(raw[:10], "%m/%d/%Y"),
        ):
            try:
                dt = parser(text)
                break
            except Exception:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC_TZ)
    return dt


def utc_to_est(dt) -> datetime | None:
    parsed = _parse_datetime(dt)
    if parsed is None:
        return None
    return parsed.astimezone(EASTERN_TZ)


def utc_to_pst(dt) -> datetime | None:
    # Kept for the requested API name. The project business timezone is America/New_York.
    return utc_to_est(dt)


def now_EST() -> datetime:
    return datetime.now(EASTERN_TZ)


def EST_date(dt) -> str:
    eastern = utc_to_est(dt)
    return eastern.strftime("%Y-%m-%d") if eastern else ""


def EST_datetime_text(dt=None) -> str:
    eastern = now_EST() if dt is None else utc_to_est(dt)
    return eastern.strftime("%Y-%m-%d %H:%M:%S") if eastern else ""


def stored_EST_date(dt) -> str:
    parsed = _parse_datetime(dt)
    if parsed is None:
        return ""
    text = str(dt).strip() if not isinstance(dt, (datetime, date)) else ""
    has_explicit_tz = any(token in text[10:] for token in ("+", "-")) or text.endswith("Z")
    if isinstance(dt, datetime) and dt.tzinfo is not None:
        has_explicit_tz = True
    if has_explicit_tz:
        return parsed.astimezone(EASTERN_TZ).strftime("%Y-%m-%d")
    return parsed.strftime("%Y-%m-%d")


def stored_EST_datetime_text(dt) -> str:
    parsed = _parse_datetime(dt)
    if parsed is None:
        return ""
    text = str(dt).strip() if not isinstance(dt, (datetime, date)) else ""
    has_explicit_tz = any(token in text[10:] for token in ("+", "-")) or text.endswith("Z")
    if isinstance(dt, datetime) and dt.tzinfo is not None:
        has_explicit_tz = True
    if has_explicit_tz:
        parsed = parsed.astimezone(EASTERN_TZ)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")
