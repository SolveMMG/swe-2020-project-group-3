"""Tests for invoice construction and the money arithmetic."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from billing.models import Invoice, InvoiceItem, Payment
from billing.services import MEAL_RATES, PARKING_RATE_PER_NIGHT, build_invoice_for_stay
from guests.models import Guest
from reservations.models import Reservation
from rooms.models import Room, RoomType


class InvoiceBuildingTestCase(TestCase):
    def setUp(self):
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.room = Room.objects.create(number="201", floor=2, room_type=self.room_type)
        self.guest = Guest.objects.create(
            first_name="Jane", last_name="Doe", phone="+254700000000",
            id_number="ID-9001", nationality="KEN",
        )

    def make_reservation(self, nights=3, meal="SC", parking=0, rate="7000.00"):
        check_in = date(2026, 6, 1)
        return Reservation.objects.create(
            guest=self.guest, room_type=self.room_type, room=self.room,
            status=Reservation.Status.CHECKED_IN,
            booking_date=check_in - timedelta(days=10),
            check_in=check_in, check_out=check_in + timedelta(days=nights),
            adults=2, meal=meal, required_car_parking_spaces=parking,
            rate_per_night=Decimal(rate),
        )

    def test_accommodation_line_is_rate_times_nights(self):
        reservation = self.make_reservation(nights=3)
        invoice = build_invoice_for_stay(reservation)
        accommodation = invoice.items.get(category=InvoiceItem.Category.ACCOMMODATION)
        self.assertEqual(accommodation.quantity, Decimal("3"))
        self.assertEqual(accommodation.unit_price, Decimal("7000.00"))
        self.assertEqual(accommodation.line_total, Decimal("21000.00"))

    def test_subtotal_tax_and_total_agree(self):
        reservation = self.make_reservation(nights=2)
        invoice = build_invoice_for_stay(reservation)
        self.assertEqual(invoice.subtotal, Decimal("14000.00"))
        # Default tax rate is 16%.
        self.assertEqual(invoice.tax_amount, Decimal("2240.00"))
        self.assertEqual(invoice.total, Decimal("16240.00"))
        self.assertEqual(invoice.subtotal + invoice.tax_amount, invoice.total)

    def test_self_catering_adds_no_meal_charge(self):
        invoice = build_invoice_for_stay(self.make_reservation(meal="SC"))
        self.assertFalse(invoice.items.filter(category=InvoiceItem.Category.MEALS).exists())

    def test_half_board_is_charged_per_guest_per_night(self):
        reservation = self.make_reservation(nights=3, meal="HB")
        invoice = build_invoice_for_stay(reservation)
        meals = invoice.items.get(category=InvoiceItem.Category.MEALS)
        # 2 adults x 3 nights
        self.assertEqual(meals.quantity, Decimal("6"))
        self.assertEqual(meals.unit_price, MEAL_RATES["HB"])
        self.assertEqual(meals.line_total, MEAL_RATES["HB"] * 6)

    def test_parking_is_charged_per_space_per_night(self):
        reservation = self.make_reservation(nights=4, parking=2)
        invoice = build_invoice_for_stay(reservation)
        parking = invoice.items.get(category=InvoiceItem.Category.PARKING)
        self.assertEqual(parking.quantity, Decimal("8"))
        self.assertEqual(parking.line_total, PARKING_RATE_PER_NIGHT * 8)

    def test_checking_out_twice_does_not_duplicate_the_bill(self):
        reservation = self.make_reservation()
        first = build_invoice_for_stay(reservation)
        second = build_invoice_for_stay(reservation)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(first.items.count(), second.items.count())

    def test_invoice_numbers_are_sequential_and_unique(self):
        first = build_invoice_for_stay(self.make_reservation())
        other_guest = Guest.objects.create(
            first_name="John", last_name="Smith", phone="+254700000001",
            id_number="ID-9002", nationality="GBR",
        )
        second_reservation = Reservation.objects.create(
            guest=other_guest, room_type=self.room_type,
            booking_date=date(2026, 7, 1), check_in=date(2026, 7, 10),
            check_out=date(2026, 7, 12), adults=1, rate_per_night=Decimal("7000.00"),
        )
        second = build_invoice_for_stay(second_reservation)
        self.assertNotEqual(first.number, second.number)
        self.assertTrue(first.number.startswith("INV-"))


class PaymentTestCase(TestCase):
    def setUp(self):
        self.room_type = RoomType.objects.create(
            name="Single", code="A", base_price=Decimal("5000.00"), capacity=1
        )
        self.guest = Guest.objects.create(
            first_name="Paul", last_name="Mwangi", phone="+254700000002",
            id_number="ID-9003", nationality="KEN",
        )
        self.reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date(2026, 5, 20), check_in=date(2026, 6, 1),
            check_out=date(2026, 6, 3), adults=1, meal="SC",
            rate_per_night=Decimal("5000.00"),
        )
        self.invoice = build_invoice_for_stay(self.reservation)
        # 2 nights x 5000 = 10000, +16% tax = 11600
        self.user = User.objects.create_user("clerk", password="x")

    def pay(self, amount, method=Payment.Method.CASH):
        payment = Payment.objects.create(
            invoice=self.invoice, amount=Decimal(amount), method=method,
            received_by=self.user,
        )
        self.invoice.refresh_status()
        return payment

    def test_new_invoice_is_unpaid_with_full_balance(self):
        self.assertEqual(self.invoice.total, Decimal("11600.00"))
        self.assertEqual(self.invoice.amount_paid, Decimal("0.00"))
        self.assertEqual(self.invoice.balance, Decimal("11600.00"))
        self.assertEqual(self.invoice.status, Invoice.Status.UNPAID)
        self.assertFalse(self.invoice.is_settled)

    def test_partial_payment_sets_part_paid(self):
        self.pay("5000.00")
        self.assertEqual(self.invoice.amount_paid, Decimal("5000.00"))
        self.assertEqual(self.invoice.balance, Decimal("6600.00"))
        self.assertEqual(self.invoice.status, Invoice.Status.PART_PAID)

    def test_full_payment_settles_the_invoice(self):
        self.pay("11600.00", Payment.Method.MPESA)
        self.assertEqual(self.invoice.balance, Decimal("0.00"))
        self.assertEqual(self.invoice.status, Invoice.Status.PAID)
        self.assertTrue(self.invoice.is_settled)

    def test_several_payments_add_up(self):
        self.pay("4000.00", Payment.Method.CASH)
        self.pay("4000.00", Payment.Method.CARD)
        self.pay("3600.00", Payment.Method.MPESA)
        self.assertEqual(self.invoice.amount_paid, Decimal("11600.00"))
        self.assertEqual(self.invoice.status, Invoice.Status.PAID)

    def test_adding_an_extra_charge_reopens_the_balance(self):
        self.pay("11600.00")
        self.assertTrue(self.invoice.is_settled)
        InvoiceItem.objects.create(
            invoice=self.invoice, category=InvoiceItem.Category.MINIBAR,
            description="Minibar", quantity=Decimal("2"), unit_price=Decimal("500.00"),
        )
        self.invoice.refresh_status()
        self.assertEqual(self.invoice.subtotal, Decimal("11000.00"))
        self.assertEqual(self.invoice.total, Decimal("12760.00"))
        self.assertEqual(self.invoice.balance, Decimal("1160.00"))
        self.assertEqual(self.invoice.status, Invoice.Status.PART_PAID)

    def test_void_invoice_keeps_its_status(self):
        self.invoice.status = Invoice.Status.VOID
        self.invoice.save()
        self.pay("11600.00")
        self.assertEqual(self.invoice.status, Invoice.Status.VOID)


class CheckOutFlowTestCase(TestCase):
    """Check-out must bill, free the room and raise a cleaning task."""

    def setUp(self):
        from accounts.models import Role

        Role.ensure_groups()
        self.user = User.objects.create_user("front", password="pw")
        self.user.groups.add(
            __import__("django.contrib.auth.models", fromlist=["Group"]).Group.objects.get(
                name=Role.RECEPTIONIST
            )
        )
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.room = Room.objects.create(
            number="301", floor=3, room_type=self.room_type, status=Room.Status.OCCUPIED
        )
        self.guest = Guest.objects.create(
            first_name="Ada", last_name="Kiptoo", phone="+254700000003",
            id_number="ID-9004", nationality="KEN",
        )
        self.reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type, room=self.room,
            status=Reservation.Status.CHECKED_IN,
            booking_date=date.today() - timedelta(days=20),
            check_in=date.today() - timedelta(days=2),
            check_out=date.today(), adults=2, meal="SC",
            rate_per_night=Decimal("7000.00"),
        )

    def test_check_out_bills_cleans_and_updates_the_guest(self):
        from housekeeping.models import HousekeepingTask

        self.client.force_login(self.user)
        response = self.client.post(
            f"/reservations/{self.reservation.pk}/check-out/", follow=True
        )
        self.assertEqual(response.status_code, 200)

        self.reservation.refresh_from_db()
        self.room.refresh_from_db()
        self.guest.refresh_from_db()

        self.assertEqual(self.reservation.status, Reservation.Status.CHECKED_OUT)
        self.assertIsNotNone(self.reservation.checked_out_at)
        self.assertEqual(self.room.status, Room.Status.CLEANING)
        self.assertTrue(self.guest.is_repeated_guest)

        invoice = Invoice.objects.get(reservation=self.reservation)
        self.assertEqual(invoice.subtotal, Decimal("14000.00"))

        task = HousekeepingTask.objects.get(reservation=self.reservation)
        self.assertEqual(task.status, HousekeepingTask.Status.PENDING)
        self.assertEqual(task.room, self.room)

    def test_completing_the_clean_releases_the_room(self):
        from housekeeping.models import HousekeepingTask

        self.client.force_login(self.user)
        self.client.post(f"/reservations/{self.reservation.pk}/check-out/", follow=True)
        task = HousekeepingTask.objects.get(reservation=self.reservation)

        task.mark_done(user=self.user)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.AVAILABLE)
        self.assertEqual(task.status, HousekeepingTask.Status.DONE)
        self.assertIsNotNone(task.completed_at)
