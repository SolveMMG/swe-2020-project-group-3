"""Housekeeping tasks, created automatically when a guest checks out."""

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from rooms.models import Room


class HousekeepingTask(models.Model):
    """
    A cleaning or maintenance job on one room.

    The usual lifecycle is: a guest checks out -> the room is set to
    "cleaning" and a task is raised -> a housekeeper is assigned -> they mark
    it done, which puts the room back to "available". Nothing else in the
    system returns a room to availability, so a room cannot be re-sold until
    somebody has actually cleaned it.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In progress"
        DONE = "done", "Done"

    class Kind(models.TextChoices):
        DEPARTURE_CLEAN = "departure", "Departure clean"
        STAYOVER_CLEAN = "stayover", "Stayover clean"
        DEEP_CLEAN = "deep", "Deep clean"
        MAINTENANCE = "maintenance", "Maintenance"

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"

    STATUS_COLOURS = {
        Status.PENDING: "warning",
        Status.IN_PROGRESS: "info",
        Status.DONE: "success",
    }

    room = models.ForeignKey(
        Room, on_delete=models.CASCADE, related_name="housekeeping_tasks"
    )
    reservation = models.ForeignKey(
        "reservations.Reservation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="housekeeping_tasks",
        help_text="The stay that triggered this task, if any.",
    )
    kind = models.CharField(
        max_length=20, choices=Kind.choices, default=Kind.DEPARTURE_CLEAN
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.NORMAL
    )
    assigned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="housekeeping_tasks",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="completed_housekeeping_tasks",
    )

    class Meta:
        ordering = ["status", "-priority", "created_at"]
        indexes = [models.Index(fields=["status"])]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} - {self.room}"

    @property
    def status_colour(self) -> str:
        """Bootstrap contextual class for this task's status badge."""
        return self.STATUS_COLOURS.get(self.status, "secondary")

    @property
    def is_open(self) -> bool:
        """True while the job still needs doing, pending or in progress."""
        return self.status != self.Status.DONE

    def mark_done(self, user: User | None = None) -> None:
        """
        Close the task and release the room.

        A maintenance job leaves the room's status alone -- engineering decides
        when a room comes back, not housekeeping.
        """
        self.status = self.Status.DONE
        self.completed_at = timezone.now()
        self.completed_by = user
        self.save(update_fields=["status", "completed_at", "completed_by"])

        if self.kind != self.Kind.MAINTENANCE and self.room.status == Room.Status.CLEANING:
            self.room.status = Room.Status.AVAILABLE
            self.room.save(update_fields=["status"])
