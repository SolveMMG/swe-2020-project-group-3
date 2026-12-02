"""Login and staff-management forms."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group, User

from accounts.models import Role, StaffProfile


class BootstrapFormMixin:
    """
    Add Bootstrap 5 classes to every widget.

    Doing it here keeps the templates free of ``class="form-control"`` noise
    and means an invalid field automatically gets the red ``is-invalid`` state.

    The ``is-invalid`` class is applied in :meth:`full_clean`, **not** in
    ``__init__``. That distinction matters: reading ``self.errors`` during
    ``__init__`` forces Django to validate the form there and then, and caches
    the result. Any subclass that narrows a field's queryset after calling
    ``super().__init__()`` -- which CheckInForm and AssignTaskForm both do --
    would be validated against the *original* queryset and then stuck with
    those errors. Django calls ``full_clean()`` lazily on the first access to
    ``errors`` or ``is_valid()``, by which point ``__init__`` has finished and
    the real queryset is in place.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.RadioSelect)):
                css = "form-check-input"
            elif isinstance(widget, forms.Select):
                css = "form-select"
            else:
                css = "form-control"
            existing = widget.attrs.get("class", "")
            widget.attrs["class"] = f"{existing} {css}".strip()
            if isinstance(widget, forms.DateInput):
                widget.input_type = "date"

    def full_clean(self):
        super().full_clean()
        for name, field in self.fields.items():
            if self._errors and name in self._errors:
                widget = field.widget
                existing = widget.attrs.get("class", "")
                if "is-invalid" not in existing:
                    widget.attrs["class"] = f"{existing} is-invalid".strip()


class StaffLoginForm(BootstrapFormMixin, AuthenticationForm):
    """Login form with friendlier wording than Django's default."""

    error_messages = {
        "invalid_login": "That username and password do not match any staff account.",
        "inactive": "That account has been deactivated. Speak to a manager.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"autofocus": True, "placeholder": "Username"}
        )
        self.fields["password"].widget.attrs.update({"placeholder": "Password"})


class StaffForm(BootstrapFormMixin, forms.ModelForm):
    """Create or edit a staff member together with their role."""

    role = forms.ChoiceField(choices=Role.CHOICES, label="Role")
    phone = forms.CharField(max_length=30, required=False)
    employee_number = forms.CharField(max_length=20, required=False)
    password = forms.CharField(
        widget=forms.PasswordInput,
        required=False,
        help_text="Leave blank to keep the current password.",
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            group = self.instance.groups.first()
            if group:
                self.fields["role"].initial = group.name
            profile = getattr(self.instance, "staff_profile", None)
            if profile:
                self.fields["phone"].initial = profile.phone
                self.fields["employee_number"].initial = profile.employee_number
        else:
            self.fields["password"].required = True
            self.fields["password"].help_text = "Set the initial password."

    def clean_employee_number(self):
        number = self.cleaned_data.get("employee_number", "").strip()
        if not number:
            return ""
        clash = StaffProfile.objects.filter(employee_number=number)
        if self.instance.pk:
            clash = clash.exclude(user=self.instance)
        if clash.exists():
            raise forms.ValidationError("That employee number is already in use.")
        return number

    def save(self, commit: bool = True) -> User:
        user = super().save(commit=False)
        password = self.cleaned_data.get("password")
        if password:
            user.set_password(password)
        user.is_staff = self.cleaned_data["role"] == Role.MANAGER
        user.save()

        Role.ensure_groups()
        user.groups.set([Group.objects.get(name=self.cleaned_data["role"])])

        StaffProfile.objects.update_or_create(
            user=user,
            defaults={
                "phone": self.cleaned_data.get("phone", ""),
                "employee_number": self.cleaned_data.get("employee_number", ""),
            },
        )
        return user
