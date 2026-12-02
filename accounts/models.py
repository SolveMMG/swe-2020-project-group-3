"""
Staff profiles layered on top of Django's built-in User and Group models.

Roles are implemented as Django auth Groups rather than a custom field, so the
standard permission machinery and the admin site keep working. The three role
names are defined once in :class:`Role` and used everywhere else.
"""

from django.contrib.auth.models import Group, User
from django.db import models


class Role:
    """The three staff roles the system recognises."""

    MANAGER = "Manager"
    RECEPTIONIST = "Receptionist"
    HOUSEKEEPING = "Housekeeping"

    ALL = (MANAGER, RECEPTIONIST, HOUSEKEEPING)

    CHOICES = (
        (MANAGER, "Admin / Manager"),
        (RECEPTIONIST, "Receptionist"),
        (HOUSEKEEPING, "Housekeeping staff"),
    )

    @classmethod
    def ensure_groups(cls) -> dict[str, Group]:
        """Create the three groups if they do not exist yet, and return them."""
        return {name: Group.objects.get_or_create(name=name)[0] for name in cls.ALL}


class StaffProfile(models.Model):
    """Extra details about a member of staff that Django's User does not hold."""

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="staff_profile"
    )
    phone = models.CharField(max_length=30, blank=True)
    employee_number = models.CharField(max_length=20, blank=True, unique=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["user__username"]

    def __str__(self) -> str:
        return f"{self.user.get_full_name() or self.user.username}"

    @property
    def role(self) -> str:
        """The first role group this user belongs to, or an empty string."""
        group = self.user.groups.first()
        return group.name if group else ""


def user_role(user) -> str:
    """Return the role name for *user*, or an empty string if they have none."""
    if not user.is_authenticated:
        return ""
    group = user.groups.first()
    return group.name if group else ""


def in_role(user, *roles: str) -> bool:
    """
    True if *user* holds any of *roles*.

    Superusers pass every check -- otherwise the first account created with
    ``createsuperuser`` would be locked out of its own system.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=roles).exists()
