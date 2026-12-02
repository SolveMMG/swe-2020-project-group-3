"""Guest registration form."""

from django import forms

from accounts.forms import BootstrapFormMixin
from guests.models import Guest


class GuestForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Guest
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "id_type",
            "id_number",
            "nationality",
            "address",
            "date_of_birth",
            "notes",
        ]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "nationality": "Three-letter country code, e.g. KEN, GBR, USA. "
            "Used by the cancellation model.",
        }

    def clean_nationality(self):
        code = self.cleaned_data["nationality"].strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise forms.ValidationError(
                "Use a three-letter country code such as KEN, GBR or USA."
            )
        return code

    def clean_id_number(self):
        number = self.cleaned_data["id_number"].strip()
        clash = Guest.objects.filter(id_number__iexact=number)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        existing = clash.first()
        if existing:
            raise forms.ValidationError(
                f"That ID number is already registered to {existing.full_name}."
            )
        return number

    def clean_date_of_birth(self):
        from datetime import date

        dob = self.cleaned_data.get("date_of_birth")
        if dob and dob > date.today():
            raise forms.ValidationError("Date of birth cannot be in the future.")
        return dob
