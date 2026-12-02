"""Room types and the physical rooms themselves."""

from django.core.validators import MinValueValidator
from django.db import models


class RoomType(models.Model):
    """
    A category of room -- Single, Double, Suite and so on.

    ``code`` mirrors the single-letter room codes used in the training dataset
    (A, B, C ...) so a reservation can be handed to the ML models using the
    same vocabulary they were trained on.
    """

    name = models.CharField(max_length=50, unique=True)
    code = models.CharField(
        max_length=2,
        unique=True,
        help_text="Single-letter code (A, B, C ...) matching the ML dataset room types.",
    )
    description = models.TextField(blank=True)
    base_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        help_text="Standard rate per night.",
    )
    capacity = models.PositiveSmallIntegerField(
        default=2, help_text="Maximum number of guests."
    )

    class Meta:
        ordering = ["base_price"]

    def __str__(self) -> str:
        return self.name

    @property
    def room_count(self) -> int:
        """How many physical rooms exist of this type."""
        return self.rooms.count()


class Room(models.Model):
    """One physical room."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        OCCUPIED = "occupied", "Occupied"
        CLEANING = "cleaning", "Cleaning"
        MAINTENANCE = "maintenance", "Maintenance"

    #: Bootstrap badge colour per status, so templates do not hard-code it.
    STATUS_COLOURS = {
        Status.AVAILABLE: "success",
        Status.OCCUPIED: "primary",
        Status.CLEANING: "warning",
        Status.MAINTENANCE: "danger",
    }

    number = models.CharField(max_length=10, unique=True)
    floor = models.PositiveSmallIntegerField(default=1)
    room_type = models.ForeignKey(
        RoomType, on_delete=models.PROTECT, related_name="rooms"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.AVAILABLE
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["floor", "number"]

    def __str__(self) -> str:
        return f"Room {self.number}"

    @property
    def status_colour(self) -> str:
        """Bootstrap contextual class for this room's status badge."""
        return self.STATUS_COLOURS.get(self.status, "secondary")

    @property
    def is_bookable(self) -> bool:
        """Maintenance rooms cannot be assigned; the other states can."""
        return self.status != self.Status.MAINTENANCE
