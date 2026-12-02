"""Housekeeping task forms."""

from django import forms
from django.contrib.auth.models import User

from accounts.forms import BootstrapFormMixin
from accounts.models import Role
from housekeeping.models import HousekeepingTask


def housekeeping_staff():
    """Users who can be assigned a cleaning job."""
    return User.objects.filter(
        groups__name__in=[Role.HOUSEKEEPING, Role.MANAGER], is_active=True
    ).distinct().order_by("first_name", "username")


class HousekeepingTaskForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousekeepingTask
        fields = ["room", "kind", "priority", "assigned_to", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = housekeeping_staff()
        self.fields["assigned_to"].required = False
        self.fields["assigned_to"].empty_label = "Unassigned"


class AssignTaskForm(BootstrapFormMixin, forms.Form):
    """Quick-assign from the task list."""

    assigned_to = forms.ModelChoiceField(
        queryset=User.objects.none(), required=False, empty_label="Unassigned"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = housekeeping_staff()
