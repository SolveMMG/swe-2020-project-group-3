"""Guest records and their booking history."""

from django.core.validators import RegexValidator
from django.db import models

phone_validator = RegexValidator(
    r"^\+?[0-9 \-()]{7,20}$",
    "Enter a valid phone number, for example +254 712 345678.",
)


class Guest(models.Model):
    """
    Somebody who stays, or has stayed, at the hotel.

    ``nationality`` is stored as an ISO-3166 three-letter code because that is
    exactly the format the cancellation model's ``country`` feature expects.
    """

    class IDType(models.TextChoices):
        NATIONAL_ID = "national_id", "National ID"
        PASSPORT = "passport", "Passport"
        DRIVING_LICENCE = "driving_licence", "Driving licence"

    first_name = models.CharField(max_length=60)
    last_name = models.CharField(max_length=60)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, validators=[phone_validator])
    id_type = models.CharField(
        max_length=20, choices=IDType.choices, default=IDType.NATIONAL_ID
    )
    id_number = models.CharField(
        "ID / passport number",
        max_length=40,
        unique=True,
        help_text="Identity document number recorded at registration.",
    )
    nationality = models.CharField(
        max_length=3,
        default="KEN",
        help_text="Three-letter country code, e.g. KEN, GBR, PRT.",
    )
    address = models.CharField(max_length=200, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    is_repeated_guest = models.BooleanField(
        default=False,
        help_text="Set automatically once the guest has completed a previous stay.",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["last_name", "first_name"]
        indexes = [models.Index(fields=["last_name", "first_name"])]

    def __str__(self) -> str:
        return self.full_name

    @property
    def full_name(self) -> str:
        """First and last name as one string, for lists and invoices."""
        return f"{self.first_name} {self.last_name}".strip()

    # -- Booking history, used both in the UI and as ML features -----------
    @property
    def previous_cancellations(self) -> int:
        """
        Bookings this guest has cancelled.

        Passed straight to the cancellation model as a feature: past behaviour
        is one of its stronger signals, so this is counted live rather than
        stored, and can never drift out of step with the bookings themselves.
        """
        return self.reservations.filter(status="cancelled").count()

    @property
    def previous_stays(self) -> int:
        """Completed stays. Also an ML feature (previous_bookings_not_canceled)."""
        return self.reservations.filter(status="checked_out").count()

    @property
    def total_reservations(self) -> int:
        """Every booking ever made by this guest, whatever its outcome."""
        return self.reservations.count()
