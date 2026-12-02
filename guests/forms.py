"""Guest registration form."""

from django import forms

from accounts.forms import BootstrapFormMixin
from guests.models import Guest


class GuestForm(BootstrapFormMixin, forms.ModelForm):
    """
    Register or update a guest.

    The three ``clean_*`` methods below each guard something the rest of the
    system depends on, so they are worth reading before changing this form.
    """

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
        """
        Normalise to an upper-case ISO-3166 alpha-3 code.

        The cancellation model was trained on codes in exactly this form, so a
        lower-case or full-length country name here would reach the model as an
        unrecognised category and quietly lose the signal.
        """
        code = self.cleaned_data["nationality"].strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise forms.ValidationError(
                "Use a three-letter country code such as KEN, GBR or USA."
            )
        return code

    def clean_id_number(self):
        """
        Reject an ID already on file, naming the guest who holds it.

        The comparison is case-insensitive because the database uniqueness
        constraint is not, so without this two records could differ only by
        letter case and both be accepted.
        """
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
        """Reject a birth date in the future, the common typing slip."""
        from datetime import date

        dob = self.cleaned_data.get("date_of_birth")
        if dob and dob > date.today():
            raise forms.ValidationError("Date of birth cannot be in the future.")
        return dob
