"""
Tests for role-based access and the shared form styling mixin.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase

from accounts.forms import BootstrapFormMixin
from accounts.models import Role, in_role, user_role
from guests.models import Guest
from housekeeping.forms import AssignTaskForm
from housekeeping.models import HousekeepingTask
from reservations.forms import CheckInForm
from reservations.models import Reservation
from rooms.models import Room, RoomType


class RoleTestCase(TestCase):
    def setUp(self):
        Role.ensure_groups()
        self.manager = User.objects.create_user("m", password="pw")
        self.manager.groups.add(Group.objects.get(name=Role.MANAGER))
        self.receptionist = User.objects.create_user("r", password="pw")
        self.receptionist.groups.add(Group.objects.get(name=Role.RECEPTIONIST))
        self.housekeeper = User.objects.create_user("h", password="pw")
        self.housekeeper.groups.add(Group.objects.get(name=Role.HOUSEKEEPING))
        self.superuser = User.objects.create_superuser("root", password="pw")

    def test_user_role_reports_the_group(self):
        self.assertEqual(user_role(self.manager), Role.MANAGER)
        self.assertEqual(user_role(self.housekeeper), Role.HOUSEKEEPING)

    def test_in_role_matches_any_listed_role(self):
        self.assertTrue(in_role(self.receptionist, Role.MANAGER, Role.RECEPTIONIST))
        self.assertFalse(in_role(self.receptionist, Role.HOUSEKEEPING))

    def test_superuser_passes_every_check(self):
        self.assertTrue(in_role(self.superuser, Role.HOUSEKEEPING))
        self.assertTrue(in_role(self.superuser, Role.MANAGER))

    def test_manager_only_pages_are_blocked_for_other_roles(self):
        for page in ["/analytics/revenue/", "/accounts/staff/", "/rooms/types/new/"]:
            self.client.force_login(self.receptionist)
            response = self.client.get(page, follow=True)
            self.assertRedirects(response, "/analytics/", msg_prefix=f"{page}: ")

    def test_housekeeping_cannot_open_billing(self):
        self.client.force_login(self.housekeeper)
        response = self.client.get("/billing/", follow=True)
        self.assertRedirects(response, "/analytics/")

    def test_receptionist_cannot_open_the_cleaning_queue(self):
        self.client.force_login(self.receptionist)
        response = self.client.get("/housekeeping/", follow=True)
        self.assertRedirects(response, "/analytics/")

    def test_manager_can_open_everything(self):
        self.client.force_login(self.manager)
        for page in ["/analytics/", "/analytics/revenue/", "/accounts/staff/",
                     "/billing/", "/housekeeping/", "/reservations/", "/rooms/"]:
            self.assertEqual(self.client.get(page).status_code, 200, page)

    def test_anonymous_users_are_sent_to_the_login_page(self):
        response = self.client.get("/reservations/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response["Location"])


class BootstrapMixinTestCase(TestCase):
    """
    Regression tests for a bug that broke check-in and task assignment.

    The mixin used to read ``self.errors`` inside ``__init__``. That forces
    Django to validate the form immediately and cache the result -- so any
    subclass narrowing a queryset *after* ``super().__init__()`` was validated
    against the placeholder queryset it was replacing, and every submission
    failed with "Select a valid choice".
    """

    def setUp(self):
        Role.ensure_groups()
        self.room_type = RoomType.objects.create(
            name="Twin", code="C", base_price=Decimal("7800.00"), capacity=2
        )
        self.room = Room.objects.create(number="210", floor=2, room_type=self.room_type)
        self.guest = Guest.objects.create(
            first_name="Ada", last_name="Test", phone="+254700000099",
            id_number="ID-MIXIN-1", nationality="KEN",
        )
        self.reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date.today() - timedelta(days=5),
            check_in=date.today(), check_out=date.today() + timedelta(days=2),
            adults=2, rate_per_night=Decimal("7800.00"),
        )

    def test_check_in_accepts_a_room_added_after_init(self):
        form = CheckInForm({"room": str(self.room.pk)}, reservation=self.reservation)
        self.assertTrue(
            form.is_valid(),
            f"CheckInForm rejected a room that is in its own queryset: {form.errors}",
        )
        self.assertEqual(form.cleaned_data["room"], self.room)

    def test_assign_task_accepts_a_housekeeper_added_after_init(self):
        housekeeper = User.objects.create_user("cleaner", password="pw")
        housekeeper.groups.add(Group.objects.get(name=Role.HOUSEKEEPING))
        form = AssignTaskForm({"assigned_to": str(housekeeper.pk)})
        self.assertTrue(
            form.is_valid(),
            f"AssignTaskForm rejected a valid housekeeper: {form.errors}",
        )

    def test_widgets_get_bootstrap_classes(self):
        form = CheckInForm(reservation=self.reservation)
        self.assertIn("form-select", form.fields["room"].widget.attrs["class"])

    def test_invalid_fields_get_the_is_invalid_class(self):
        form = CheckInForm({"room": "999999"}, reservation=self.reservation)
        self.assertFalse(form.is_valid())
        self.assertIn("is-invalid", form.fields["room"].widget.attrs["class"])

    def test_valid_fields_do_not_get_the_is_invalid_class(self):
        form = CheckInForm({"room": str(self.room.pk)}, reservation=self.reservation)
        self.assertTrue(form.is_valid())
        self.assertNotIn("is-invalid", form.fields["room"].widget.attrs["class"])


class CheckInViewTestCase(TestCase):
    """The check-in view end to end, since that is where the bug surfaced."""

    def setUp(self):
        Role.ensure_groups()
        self.user = User.objects.create_user("front", password="pw")
        self.user.groups.add(Group.objects.get(name=Role.RECEPTIONIST))
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.room = Room.objects.create(number="101", floor=1, room_type=self.room_type)
        self.guest = Guest.objects.create(
            first_name="Joy", last_name="Mwangi", phone="+254700000098",
            id_number="ID-CHECKIN-1", nationality="KEN",
        )
        self.reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date.today() - timedelta(days=3),
            check_in=date.today(), check_out=date.today() + timedelta(days=2),
            adults=2, rate_per_night=Decimal("7000.00"),
        )

    def test_check_in_assigns_the_room_and_occupies_it(self):
        self.client.force_login(self.user)
        response = self.client.post(
            f"/reservations/{self.reservation.pk}/check-in/",
            {"room": self.room.pk}, follow=True,
        )
        self.assertEqual(response.status_code, 200)

        self.reservation.refresh_from_db()
        self.room.refresh_from_db()
        self.assertEqual(self.reservation.status, Reservation.Status.CHECKED_IN)
        self.assertEqual(self.reservation.room, self.room)
        self.assertEqual(self.room.status, Room.Status.OCCUPIED)
        self.assertIsNotNone(self.reservation.checked_in_at)

    def test_a_room_already_occupied_cannot_be_assigned_again(self):
        other_guest = Guest.objects.create(
            first_name="Sam", last_name="Kip", phone="+254700000097",
            id_number="ID-CHECKIN-2", nationality="KEN",
        )
        Reservation.objects.create(
            guest=other_guest, room_type=self.room_type, room=self.room,
            status=Reservation.Status.CHECKED_IN,
            booking_date=date.today() - timedelta(days=3),
            check_in=date.today(), check_out=date.today() + timedelta(days=2),
            adults=1, rate_per_night=Decimal("7000.00"),
        )
        form = CheckInForm({"room": str(self.room.pk)}, reservation=self.reservation)
        self.assertFalse(form.is_valid())

    def test_cannot_check_in_a_cancelled_booking(self):
        self.reservation.cancel("Test")
        self.client.force_login(self.user)
        response = self.client.get(
            f"/reservations/{self.reservation.pk}/check-in/", follow=True
        )
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, Reservation.Status.CANCELLED)
        self.assertRedirects(
            response, f"/reservations/{self.reservation.pk}/"
        )
