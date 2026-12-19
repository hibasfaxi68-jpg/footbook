"""Pure booking rules shared by the booking agent and regression tests."""
from datetime import datetime, timedelta


def valid_duration(hours: int) -> bool:
    return isinstance(hours, int) and 1 <= hours <= 5


def within_opening_hours(start: datetime, duration_hours: int, opens_at: str, closes_at: str) -> bool:
    if not valid_duration(duration_hours):
        return False
    try:
        opening = datetime.combine(start.date(), datetime.strptime(opens_at, "%H:%M").time())
        closing = datetime.combine(start.date(), datetime.strptime(closes_at, "%H:%M").time())
    except (TypeError, ValueError):
        return False
    # A 00:00 closing time means midnight at the end of this operating day.
    if closes_at == "00:00":
        closing += timedelta(days=1)
    end = start + timedelta(hours=duration_hours)
    return start >= opening and end <= closing


def overlaps(start: datetime, duration_hours: int, other_start: datetime, other_duration_hours: int) -> bool:
    end = start + timedelta(hours=duration_hours)
    other_end = other_start + timedelta(hours=other_duration_hours)
    return start < other_end and other_start < end


def hold_is_active(status: str, created_at: datetime, now_utc: datetime, hold_minutes: int = 20) -> bool:
    if status == "confirmed":
        return True
    return status == "pending_advance" and created_at >= now_utc - timedelta(minutes=hold_minutes)


def booking_total(price_per_hour: int, duration_hours: int) -> int:
    if not valid_duration(duration_hours) or not isinstance(price_per_hour, int) or price_per_hour < 1:
        raise ValueError("Invalid price or duration")
    return price_per_hour * duration_hours


def booking_amounts(price_per_hour: int, duration_hours: int, advance_cap: int = 20) -> tuple[int, int, int]:
    """Return total, advance, and remaining amounts for a booking."""
    total = booking_total(price_per_hour, duration_hours)
    advance = min(advance_cap, total)
    return total, advance, total - advance
