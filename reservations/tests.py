"""
Tests for availability checking -- the rule that stops the hotel selling the
same room twice.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from guests.models import Guest
from reservations.models import (
    Reservation,
    available_rooms,
    count_available_rooms,
    is_room_available,
)
from rooms.models import Room, RoomType


class AvailabilityTestCase(TestCase):
    """A two-room hotel makes the arithmetic easy to reason about."""

    def setUp(self):
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.other_type = RoomType.objects.create(
            name="Single", code="A", base_price=Decimal("4000.00"), capacity=1
        )
        self.room_1 = Room.objects.create(number="101", floor=1, room_type=self.room_type)
        self.room_2 = Room.objects.create(number="102", floor=1, room_type=self.room_type)
        self.guest = Guest.objects.create(
            first_name="Test", last_name="Guest", phone="+254700000000",
            id_number="ID-0001", nationality="KEN",
        )
        self.monday = date(2026, 6, 1)

    def book(self, check_in, check_out, status=Reservation.Status.CONFIRMED, room=None,
             room_type=None):
        return Reservation.objects.create(
            guest=self.guest,
            room_type=room_type or self.room_type,
            room=room,
            status=status,
            booking_date=check_in - timedelta(days=10),
            check_in=check_in,
            check_out=check_out,
            adults=2,
            rate_per_night=Decimal("7000.00"),
        )

    # -- counting ------------------------------------------------------
    def test_all_rooms_free_when_nothing_booked(self):
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=2))
        self.assertEqual(free, 2)

    def test_booking_reduces_the_count(self):
        self.book(self.monday, self.monday + timedelta(days=3))
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=2))
        self.assertEqual(free, 1)

    def test_two_bookings_fill_the_hotel(self):
        self.book(self.monday, self.monday + timedelta(days=3))
        self.book(self.monday, self.monday + timedelta(days=3))
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=3))
        self.assertEqual(free, 0)

    def test_cancelled_booking_releases_its_room(self):
        reservation = self.book(self.monday, self.monday + timedelta(days=3))
        reservation.cancel("Changed their mind")
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=3))
        self.assertEqual(free, 2)

    def test_checked_out_booking_does_not_block(self):
        self.book(
            self.monday, self.monday + timedelta(days=3),
            status=Reservation.Status.CHECKED_OUT,
        )
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=3))
        self.assertEqual(free, 2)

    def test_other_room_types_are_unaffected(self):
        self.book(self.monday, self.monday + timedelta(days=3))
        free = count_available_rooms(self.other_type, self.monday, self.monday + timedelta(days=3))
        self.assertEqual(free, 0)  # no Single rooms exist at all

    def test_maintenance_rooms_are_not_sellable(self):
        self.room_2.status = Room.Status.MAINTENANCE
        self.room_2.save()
        free = count_available_rooms(self.room_type, self.monday, self.monday + timedelta(days=2))
        self.assertEqual(free, 1)

    # -- overlap rules --------------------------------------------------
    def test_back_to_back_stays_do_not_clash(self):
        """One guest leaving on the 4th and another arriving on the 4th is fine."""
        self.book(self.monday, self.monday + timedelta(days=3))
        self.book(self.monday, self.monday + timedelta(days=3))
        free = count_available_rooms(
            self.room_type,
            self.monday + timedelta(days=3),
            self.monday + timedelta(days=5),
        )
        self.assertEqual(free, 2)

    def test_partial_overlap_is_a_clash(self):
        self.book(self.monday, self.monday + timedelta(days=5))
        self.book(self.monday, self.monday + timedelta(days=5))
        free = count_available_rooms(
            self.room_type,
            self.monday + timedelta(days=4),
            self.monday + timedelta(days=7),
        )
        self.assertEqual(free, 0)

    def test_stay_entirely_inside_another_is_a_clash(self):
        self.book(self.monday, self.monday + timedelta(days=10))
        self.book(self.monday, self.monday + timedelta(days=10))
        free = count_available_rooms(
            self.room_type,
            self.monday + timedelta(days=3),
            self.monday + timedelta(days=5),
        )
        self.assertEqual(free, 0)

    def test_stay_before_the_booking_is_free(self):
        self.book(self.monday + timedelta(days=10), self.monday + timedelta(days=12))
        free = count_available_rooms(
            self.room_type, self.monday, self.monday + timedelta(days=3)
        )
        self.assertEqual(free, 2)

    # -- specific rooms --------------------------------------------------
    def test_specific_room_is_blocked_while_assigned(self):
        self.book(
            self.monday, self.monday + timedelta(days=3),
            status=Reservation.Status.CHECKED_IN, room=self.room_1,
        )
        self.assertFalse(
            is_room_available(self.room_1, self.monday, self.monday + timedelta(days=2))
        )
        self.assertTrue(
            is_room_available(self.room_2, self.monday, self.monday + timedelta(days=2))
        )

    def test_available_rooms_excludes_the_assigned_one(self):
        self.book(
            self.monday, self.monday + timedelta(days=3),
            status=Reservation.Status.CHECKED_IN, room=self.room_1,
        )
        free = available_rooms(self.room_type, self.monday, self.monday + timedelta(days=2))
        self.assertEqual(list(free), [self.room_2])

    # -- validation ------------------------------------------------------
    def test_overbooking_is_rejected_by_clean(self):
        self.book(self.monday, self.monday + timedelta(days=3))
        self.book(self.monday, self.monday + timedelta(days=3))
        third = Reservation(
            guest=self.guest, room_type=self.room_type,
            booking_date=self.monday - timedelta(days=5),
            check_in=self.monday, check_out=self.monday + timedelta(days=2),
            adults=2, rate_per_night=Decimal("7000.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            third.full_clean()
        self.assertIn("room_type", ctx.exception.error_dict)

    def test_editing_a_booking_does_not_clash_with_itself(self):
        reservation = self.book(self.monday, self.monday + timedelta(days=3))
        self.book(self.monday, self.monday + timedelta(days=3))
        reservation.check_out = self.monday + timedelta(days=4)
        reservation.full_clean()  # must not raise

    def test_check_out_must_be_after_check_in(self):
        reservation = Reservation(
            guest=self.guest, room_type=self.room_type,
            booking_date=self.monday, check_in=self.monday, check_out=self.monday,
            adults=1, rate_per_night=Decimal("7000.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            reservation.full_clean()
        self.assertIn("check_out", ctx.exception.error_dict)

    def test_party_cannot_exceed_room_capacity(self):
        reservation = Reservation(
            guest=self.guest, room_type=self.room_type,
            booking_date=self.monday, check_in=self.monday,
            check_out=self.monday + timedelta(days=1),
            adults=4, rate_per_night=Decimal("7000.00"),
        )
        with self.assertRaises(ValidationError):
            reservation.full_clean()

    def test_arrival_cannot_precede_the_booking_date(self):
        reservation = Reservation(
            guest=self.guest, room_type=self.room_type,
            booking_date=self.monday, check_in=self.monday - timedelta(days=2),
            check_out=self.monday, adults=1, rate_per_night=Decimal("7000.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            reservation.full_clean()
        self.assertIn("check_in", ctx.exception.error_dict)


class DerivedFieldTestCase(TestCase):
    """Lead time, nights and the weekday/weekend split feed the ML models."""

    def setUp(self):
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.guest = Guest.objects.create(
            first_name="Test", last_name="Guest", phone="+254700000000",
            id_number="ID-0002", nationality="KEN",
        )

    def make(self, booking_date, check_in, check_out):
        return Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=booking_date, check_in=check_in, check_out=check_out,
            adults=2, rate_per_night=Decimal("7000.00"),
        )

    def test_lead_time_is_days_between_booking_and_arrival(self):
        reservation = self.make(date(2026, 5, 1), date(2026, 6, 1), date(2026, 6, 3))
        self.assertEqual(reservation.lead_time, 31)

    def test_lead_time_is_zero_for_a_walk_in(self):
        reservation = self.make(date(2026, 6, 1), date(2026, 6, 1), date(2026, 6, 2))
        self.assertEqual(reservation.lead_time, 0)

    def test_nights_counts_the_half_open_interval(self):
        reservation = self.make(date(2026, 5, 1), date(2026, 6, 1), date(2026, 6, 4))
        self.assertEqual(reservation.nights, 3)

    def test_weekend_and_week_nights_sum_to_total(self):
        # 2026-06-01 is a Monday; a 7-night stay covers Fri and Sat.
        reservation = self.make(date(2026, 5, 1), date(2026, 6, 1), date(2026, 6, 8))
        self.assertEqual(reservation.nights, 7)
        self.assertEqual(reservation.weekend_nights, 2)
        self.assertEqual(reservation.week_nights, 5)
        self.assertEqual(
            reservation.weekend_nights + reservation.week_nights, reservation.nights
        )

    def test_room_charge_is_rate_times_nights(self):
        reservation = self.make(date(2026, 5, 1), date(2026, 6, 1), date(2026, 6, 4))
        self.assertEqual(reservation.room_charge, Decimal("21000.00"))

    def test_reference_is_generated_and_unique(self):
        first = self.make(date(2026, 5, 1), date(2026, 6, 1), date(2026, 6, 2))
        second = self.make(date(2026, 5, 1), date(2026, 7, 1), date(2026, 7, 2))
        self.assertTrue(first.reference.startswith("BK-"))
        self.assertNotEqual(first.reference, second.reference)

    def test_rate_defaults_to_the_room_type_base_price(self):
        reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date(2026, 5, 1), check_in=date(2026, 8, 1),
            check_out=date(2026, 8, 3), adults=2,
        )
        self.assertEqual(reservation.rate_per_night, Decimal("7000.00"))
