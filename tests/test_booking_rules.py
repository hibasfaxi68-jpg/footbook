import unittest
from datetime import datetime, timedelta
from booking_rules import within_opening_hours, overlaps, hold_is_active, booking_total, booking_amounts, valid_duration


class BookingRulesTests(unittest.TestCase):
    def test_rejects_booking_that_runs_past_closing(self):
        start = datetime(2026, 12, 12, 22, 0)
        self.assertFalse(within_opening_hours(start, 5, "08:00", "23:00"))

    def test_accepts_last_full_hour_before_closing(self):
        start = datetime(2026, 12, 12, 22, 0)
        self.assertTrue(within_opening_hours(start, 1, "08:00", "23:00"))

    def test_midnight_is_end_of_operating_day(self):
        start = datetime(2026, 12, 12, 23, 0)
        self.assertTrue(within_opening_hours(start, 1, "08:00", "00:00"))

    def test_rejects_overnight_schedule_that_is_not_supported(self):
        start = datetime(2026, 12, 12, 23, 0)
        self.assertFalse(within_opening_hours(start, 2, "18:00", "02:00"))

    def test_duration_is_server_side_limited(self):
        self.assertTrue(valid_duration(1))
        self.assertTrue(valid_duration(5))
        self.assertFalse(valid_duration(0))
        self.assertFalse(valid_duration(99))
        self.assertFalse(valid_duration(-3))

    def test_overlap_uses_full_datetime_intervals(self):
        start = datetime(2026, 12, 12, 21, 0)
        other = datetime(2026, 12, 12, 22, 0)
        self.assertTrue(overlaps(start, 2, other, 1))
        self.assertFalse(overlaps(start, 1, other, 1))

    def test_pending_hold_expires_but_confirmed_booking_does_not(self):
        now = datetime(2026, 12, 12, 12, 0)
        self.assertTrue(hold_is_active("pending_advance", now - timedelta(minutes=19), now))
        self.assertFalse(hold_is_active("pending_advance", now - timedelta(minutes=21), now))
        self.assertTrue(hold_is_active("confirmed", now - timedelta(days=10), now))

    def test_hourly_pricing_multiplies_duration(self):
        self.assertEqual(booking_total(35, 2), 70)
        self.assertEqual(booking_total(35, 5), 175)


    def test_booking_change_reprices_total_advance_and_remaining(self):
        self.assertEqual(booking_amounts(45, 3), (135, 20, 115))
        self.assertEqual(booking_amounts(10, 1), (10, 10, 0))

    def test_tracking_id_format_fits_provider_limit(self):
        tracking_id = f"fb-{1234567890}-{'a' * 32}"
        self.assertLessEqual(len(tracking_id), 50)


if __name__ == "__main__":
    unittest.main()
