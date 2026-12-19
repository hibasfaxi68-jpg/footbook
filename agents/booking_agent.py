from datetime import timedelta, datetime
from zoneinfo import ZoneInfo
from database import Booking, FieldAvailability
from booking_rules import within_opening_hours, overlaps, hold_is_active, booking_total, booking_amounts

class BookingAgent:
    def check_and_create(self, field, start, duration, players, client_id, language="en"):
        if duration < 1 or duration > 5 or start <= datetime.now(ZoneInfo("Africa/Tunis")).replace(tzinfo=None):
            return {"ok": False, "message": "Choose a future time and a duration between 1 and 5 hours."}
        end = start + timedelta(hours=duration)
        schedule = FieldAvailability.query.filter_by(field_id=field.id, weekday=start.weekday()).first()
        if not schedule:
            messages = {"en": "This field is closed on that day. Choose another date.", "fr": "Ce terrain est fermé ce jour-là. Choisissez un autre jour.", "ar": "هذا الملعب مغلق في ذلك اليوم. اختر يوماً آخر."}
            return {"ok": False, "message": messages.get(language, messages["en"])}
        if not within_opening_hours(start, duration, schedule.opens_at, schedule.closes_at):
            messages = {"en": f"This field is open from {schedule.opens_at} to {schedule.closes_at} that day. Choose another time or a shorter duration.", "fr": f"Ce terrain est ouvert de {schedule.opens_at} à {schedule.closes_at} ce jour-là. Choisissez un autre horaire ou une durée plus courte.", "ar": f"هذا الملعب مفتوح من {schedule.opens_at} إلى {schedule.closes_at} في ذلك اليوم. اختر وقتاً آخر أو مدة أقصر."}
            return {"ok": False, "message": messages.get(language, messages["en"])}
        existing = Booking.query.filter(
            Booking.field_id == field.id,
            Booking.status.in_(["pending_advance", "confirmed"]),
            Booking.start_at < end
        ).all()
        now_utc = datetime.utcnow()
        existing = [item for item in existing if hold_is_active(item.status, item.created_at, now_utc)]
        for item in existing:
            if overlaps(start, duration, item.start_at, item.duration_hours):
                messages = {"en": "This time slot has just been booked. Choose another time.", "fr": "Ce créneau vient d'être réservé. Choisissez un autre horaire.", "ar": "تم حجز هذا الموعد للتو. اختر وقتاً آخر."}
                return {"ok": False, "message": messages.get(language, messages["en"])}
        total = booking_total(field.price_tnd or 70, duration)
        advance = min(20, total)
        booking = Booking(field_id=field.id, client_id=client_id, start_at=start,
                          duration_hours=duration, players=players, total_tnd=total,
                          advance_tnd=advance, remaining_tnd=total-advance)
        return {"ok": True, "booking": booking}

    def check_and_change(self, booking, new_start, duration, language="en"):
        if booking.status != "pending_advance" or booking.created_at < datetime.utcnow() - timedelta(minutes=20) or new_start <= datetime.now(ZoneInfo("Africa/Tunis")).replace(tzinfo=None) or duration < 1 or duration > 5:
            return {"ok": False, "message": "Only future pending bookings can be changed; duration must be 1–5 hours."}
        end = new_start + timedelta(hours=duration)
        schedule = FieldAvailability.query.filter_by(field_id=booking.field_id, weekday=new_start.weekday()).first()
        if not schedule:
            messages = {"en": "This field is closed on that day.", "fr": "Ce terrain est fermé ce jour-là.", "ar": "هذا الملعب مغلق في ذلك اليوم."}
            return {"ok": False, "message": messages.get(language, messages["en"])}
        if not within_opening_hours(new_start, duration, schedule.opens_at, schedule.closes_at):
            messages = {"en": f"Allowed hours: {schedule.opens_at} to {schedule.closes_at}.", "fr": f"Horaires autorisés : {schedule.opens_at} à {schedule.closes_at}.", "ar": f"ساعات العمل المسموحة: من {schedule.opens_at} إلى {schedule.closes_at}."}
            return {"ok": False, "message": messages.get(language, messages["en"])}
        existing = Booking.query.filter(
            Booking.field_id == booking.field_id,
            Booking.id != booking.id,
            Booking.status.in_(["pending_advance", "confirmed"]),
            Booking.start_at < end
        ).all()
        now_utc = datetime.utcnow()
        existing = [item for item in existing if hold_is_active(item.status, item.created_at, now_utc)]
        for item in existing:
            if overlaps(new_start, duration, item.start_at, item.duration_hours):
                messages = {"en": "This new time slot is not available.", "fr": "Ce nouveau créneau n'est pas disponible.", "ar": "هذا الموعد الجديد غير متاح."}
                return {"ok": False, "message": messages.get(language, messages["en"])}
        # A duration change must also update every displayed/collected amount.
        # Otherwise a longer booking could retain the old, lower total.
        total, advance, remaining = booking_amounts(booking.field.price_tnd or 70, duration)
        booking.start_at = new_start
        booking.duration_hours = duration
        booking.total_tnd = total
        booking.advance_tnd = advance
        booking.remaining_tnd = remaining
        return {"ok": True}
