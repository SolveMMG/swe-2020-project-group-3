"""
Reservations: the centre of the system.

A reservation records everything the front desk needs *and* every field the
cancellation / revenue models were trained on, so that a booking can be scored
the moment it is saved. Fields whose only purpose is to feed the models are
grouped together and labelled as such.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

from guests.models import Guest
from rooms.models import Room, RoomType


class ReservationQuerySet(models.QuerySet):
    """Reusable filters -- defined once so every view asks the same question."""

    def active(self):
        """Bookings that still hold a room: not cancelled and not departed."""
        return self.filter(
            status__in=[
                Reservation.Status.PENDING,
                Reservation.Status.CONFIRMED,
                Reservation.Status.CHECKED_IN,
            ]
        )

    def overlapping(self, check_in: date, check_out: date):
        """
        Bookings whose stay overlaps the half-open interval [check_in, check_out).

        A guest departing on the 10th and another arriving on the 10th do not
        clash, which is why the comparison is strict on both sides.
        """
        return self.filter(check_in__lt=check_out, check_out__gt=check_in)

    def arriving_on(self, day: date):
        return self.filter(check_in=day).exclude(status=Reservation.Status.CANCELLED)

    def departing_on(self, day: date):
        return self.filter(check_out=day).exclude(status=Reservation.Status.CANCELLED)

    def in_house(self):
        return self.filter(status=Reservation.Status.CHECKED_IN)

    def high_risk(self):
        from analytics.ml_service import RISK_HIGH_THRESHOLD

        return self.active().filter(cancellation_risk__gte=RISK_HIGH_THRESHOLD)


class Reservation(models.Model):
    """One booking, from enquiry through to check-out."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        CHECKED_IN = "checked_in", "Checked in"
        CHECKED_OUT = "checked_out", "Checked out"
        CANCELLED = "cancelled", "Cancelled"
        NO_SHOW = "no_show", "No show"

    STATUS_COLOURS = {
        Status.PENDING: "secondary",
        Status.CONFIRMED: "info",
        Status.CHECKED_IN: "primary",
        Status.CHECKED_OUT: "success",
        Status.CANCELLED: "danger",
        Status.NO_SHOW: "dark",
    }

    # -- Meal plans, mirroring the dataset's `meal` column ----------------
    class Meal(models.TextChoices):
        BB = "BB", "Bed & Breakfast"
        HB = "HB", "Half board"
        FB = "FB", "Full board"
        SC = "SC", "Self catering / no meal"

    # -- Deposit types, mirroring the dataset's `deposit_type` ------------
    class Deposit(models.TextChoices):
        NO_DEPOSIT = "No Deposit", "No deposit"
        NON_REFUND = "Non Refund", "Non-refundable"
        REFUNDABLE = "Refundable", "Refundable"

    # -- Market segments, mirroring the dataset's `market_segment` --------
    class MarketSegment(models.TextChoices):
        ONLINE_TA = "Online TA", "Online travel agent"
        OFFLINE_TA = "Offline TA/TO", "Offline travel agent / tour operator"
        DIRECT = "Direct", "Direct"
        CORPORATE = "Corporate", "Corporate"
        GROUPS = "Groups", "Groups"
        COMPLEMENTARY = "Complementary", "Complementary"
        AVIATION = "Aviation", "Aviation"

    class DistributionChannel(models.TextChoices):
        DIRECT = "Direct", "Direct"
        TA_TO = "TA/TO", "Travel agent / tour operator"
        CORPORATE = "Corporate", "Corporate"
        GDS = "GDS", "Global distribution system"

    class CustomerType(models.TextChoices):
        TRANSIENT = "Transient", "Transient"
        TRANSIENT_PARTY = "Transient-Party", "Transient party"
        CONTRACT = "Contract", "Contract"
        GROUP = "Group", "Group"

    reference = models.CharField(max_length=12, unique=True, editable=False)
    guest = models.ForeignKey(
        Guest, on_delete=models.PROTECT, related_name="reservations"
    )
    room_type = models.ForeignKey(
        RoomType, on_delete=models.PROTECT, related_name="reservations"
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reservations",
        help_text="Assigned at check-in.",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.CONFIRMED
    )

    # -- Dates ------------------------------------------------------------
    booking_date = models.DateField(
        default=date.today, help_text="The day the booking was taken."
    )
    check_in = models.DateField(help_text="Arrival date.")
    check_out = models.DateField(help_text="Departure date.")

    # -- Party ------------------------------------------------------------
    adults = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    children = models.PositiveSmallIntegerField(default=0)
    babies = models.PositiveSmallIntegerField(default=0)

    # -- Commercial terms --------------------------------------------------
    meal = models.CharField(max_length=4, choices=Meal.choices, default=Meal.BB)
    deposit_type = models.CharField(
        max_length=20, choices=Deposit.choices, default=Deposit.NO_DEPOSIT
    )
    market_segment = models.CharField(
        max_length=20, choices=MarketSegment.choices, default=MarketSegment.DIRECT
    )
    distribution_channel = models.CharField(
        max_length=20,
        choices=DistributionChannel.choices,
        default=DistributionChannel.DIRECT,
    )
    customer_type = models.CharField(
        max_length=20, choices=CustomerType.choices, default=CustomerType.TRANSIENT
    )
    rate_per_night = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        help_text="Agreed nightly rate. Defaults to the room type's base price.",
    )

    # -- Requests ----------------------------------------------------------
    special_requests = models.TextField(blank=True)
    required_car_parking_spaces = models.PositiveSmallIntegerField(default=0)
    booking_changes = models.PositiveSmallIntegerField(
        default=0, editable=False, help_text="Incremented each time the booking is edited."
    )
    days_in_waiting_list = models.PositiveSmallIntegerField(default=0)

    # -- ML output, written by analytics.ml_service -----------------------
    cancellation_risk = models.FloatField(
        null=True,
        blank=True,
        editable=False,
        help_text="Predicted probability that this booking is cancelled (0-1).",
    )
    predicted_adr = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        editable=False,
        help_text="Model-estimated average daily rate for this booking.",
    )
    risk_scored_at = models.DateTimeField(null=True, blank=True, editable=False)

    # -- Audit -------------------------------------------------------------
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=200, blank=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_out_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ReservationQuerySet.as_manager()

    class Meta:
        ordering = ["-check_in", "-created_at"]
        indexes = [
            models.Index(fields=["check_in", "check_out"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self) -> str:
        return f"{self.reference} - {self.guest.full_name}"

    def get_absolute_url(self) -> str:
        return reverse("reservations:detail", args=[self.pk])

    # ------------------------------------------------------------------
    # Derived values
    # ------------------------------------------------------------------
    @property
    def nights(self) -> int:
        """Nights stayed. Always at least 1 for a valid booking."""
        if not self.check_in or not self.check_out:
            return 0
        return max((self.check_out - self.check_in).days, 0)

    @property
    def lead_time(self) -> int:
        """
        Days between taking the booking and arrival.

        Auto-calculated rather than entered, because it is one of the strongest
        cancellation predictors and must match how the model was trained.
        """
        if not self.booking_date or not self.check_in:
            return 0
        return max((self.check_in - self.booking_date).days, 0)

    @property
    def total_guests(self) -> int:
        return self.adults + self.children + self.babies

    @property
    def weekend_nights(self) -> int:
        """Friday and Saturday nights within the stay."""
        return sum(
            1
            for offset in range(self.nights)
            if (self.check_in + timedelta(days=offset)).weekday() >= 5
        )

    @property
    def week_nights(self) -> int:
        return self.nights - self.weekend_nights

    @property
    def room_charge(self) -> Decimal:
        """Accommodation cost before extras."""
        return (self.rate_per_night or Decimal("0")) * self.nights

    @property
    def estimated_revenue(self) -> Decimal | None:
        """Model-estimated revenue: predicted nightly rate x nights."""
        if self.predicted_adr is None:
            return None
        return self.predicted_adr * self.nights

    @property
    def status_colour(self) -> str:
        return self.STATUS_COLOURS.get(self.status, "secondary")

    @property
    def risk_band(self) -> str | None:
        """``"low"`` / ``"medium"`` / ``"high"``, or None if never scored."""
        from analytics.ml_service import risk_band

        if self.cancellation_risk is None:
            return None
        return risk_band(self.cancellation_risk)

    @property
    def risk_colour(self) -> str:
        return {"low": "success", "medium": "warning", "high": "danger"}.get(
            self.risk_band or "", "secondary"
        )

    @property
    def risk_percent(self) -> int | None:
        if self.cancellation_risk is None:
            return None
        return round(self.cancellation_risk * 100)

    @property
    def is_active(self) -> bool:
        return self.status in {
            self.Status.PENDING,
            self.Status.CONFIRMED,
            self.Status.CHECKED_IN,
        }

    @property
    def can_check_in(self) -> bool:
        return self.status in {self.Status.PENDING, self.Status.CONFIRMED}

    @property
    def can_check_out(self) -> bool:
        return self.status == self.Status.CHECKED_IN

    @property
    def can_cancel(self) -> bool:
        return self.status in {self.Status.PENDING, self.Status.CONFIRMED}

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def clean(self) -> None:
        errors: dict[str, str] = {}

        if self.check_in and self.check_out and self.check_out <= self.check_in:
            errors["check_out"] = "Check-out must be at least one night after check-in."

        if self.booking_date and self.check_in and self.check_in < self.booking_date:
            errors["check_in"] = "Arrival cannot be before the date the booking was taken."

        if self.total_guests < 1:
            errors["adults"] = "A reservation needs at least one guest."

        if self.room_type_id and self.total_guests > self.room_type.capacity:
            errors["adults"] = (
                f"{self.room_type.name} holds up to {self.room_type.capacity} guests, "
                f"but {self.total_guests} were entered."
            )

        # Availability: only enforced for bookings that still hold a room.
        if (
            self.room_type_id
            and self.check_in
            and self.check_out
            and self.check_out > self.check_in
            and self.is_active
        ):
            free = count_available_rooms(
                self.room_type, self.check_in, self.check_out, exclude_pk=self.pk
            )
            if free < 1:
                errors["room_type"] = (
                    f"No {self.room_type.name} is free from "
                    f"{self.check_in:%d %b %Y} to {self.check_out:%d %b %Y}. "
                    "Try different dates or another room type."
                )

        # A specific room, once assigned, must not be double-booked.
        if self.room_id and self.check_in and self.check_out and self.is_active:
            clash = (
                Reservation.objects.active()
                .overlapping(self.check_in, self.check_out)
                .filter(room=self.room)
                .exclude(pk=self.pk)
                .first()
            )
            if clash:
                errors["room"] = (
                    f"{self.room} is already held by reservation {clash.reference} "
                    f"for those dates."
                )

        if errors:
            raise ValidationError(errors)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = self._generate_reference()
        if self.rate_per_night in (None, "") and self.room_type_id:
            self.rate_per_night = self.room_type.base_price
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_reference() -> str:
        """Human-friendly booking reference, e.g. ``BK-2026-0041``."""
        year = timezone.now().year
        prefix = f"BK-{year}-"
        last = (
            Reservation.objects.filter(reference__startswith=prefix)
            .order_by("-reference")
            .values_list("reference", flat=True)
            .first()
        )
        sequence = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{sequence:04d}"

    # ------------------------------------------------------------------
    # Workflow transitions
    # ------------------------------------------------------------------
    def cancel(self, reason: str = "") -> None:
        self.status = self.Status.CANCELLED
        self.cancellation_reason = reason
        self.cancelled_at = timezone.now()
        if self.room_id and self.room.status == Room.Status.OCCUPIED:
            self.room.status = Room.Status.AVAILABLE
            self.room.save(update_fields=["status"])
        self.room = None
        self.save()


# ----------------------------------------------------------------------
# Availability helpers
# ----------------------------------------------------------------------
def available_rooms(
    room_type: RoomType | None,
    check_in: date,
    check_out: date,
    exclude_pk: int | None = None,
):
    """
    Rooms of *room_type* with nothing booked over [check_in, check_out).

    Rooms under maintenance are excluded outright. Rooms merely being cleaned
    are still offered, because housekeeping will have finished by arrival.
    """
    taken = (
        Reservation.objects.active()
        .overlapping(check_in, check_out)
        .exclude(pk=exclude_pk)
        .exclude(room__isnull=True)
        .values_list("room_id", flat=True)
    )
    queryset = Room.objects.exclude(status=Room.Status.MAINTENANCE).exclude(
        pk__in=list(taken)
    )
    if room_type is not None:
        queryset = queryset.filter(room_type=room_type)
    return queryset


def count_available_rooms(
    room_type: RoomType,
    check_in: date,
    check_out: date,
    exclude_pk: int | None = None,
) -> int:
    """
    How many rooms of *room_type* could still be sold for those dates.

    Counts physical rooms minus every active booking of that type overlapping
    the window -- including bookings that have no specific room assigned yet,
    which is the normal state before check-in. Without that second part the
    hotel would happily sell the same ten rooms a hundred times over.
    """
    total_rooms = Room.objects.filter(room_type=room_type).exclude(
        status=Room.Status.MAINTENANCE
    ).count()
    held = (
        Reservation.objects.active()
        .overlapping(check_in, check_out)
        .filter(room_type=room_type)
        .exclude(pk=exclude_pk)
        .count()
    )
    return total_rooms - held


def is_room_available(
    room: Room, check_in: date, check_out: date, exclude_pk: int | None = None
) -> bool:
    """True if this exact room is free for the whole window."""
    if room.status == Room.Status.MAINTENANCE:
        return False
    return (
        not Reservation.objects.active()
        .overlapping(check_in, check_out)
        .filter(room=room)
        .exclude(pk=exclude_pk)
        .exists()
    )
