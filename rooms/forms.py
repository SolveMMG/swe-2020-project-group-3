"""Room and room-type forms."""

from django import forms

from accounts.forms import BootstrapFormMixin
from rooms.models import Room, RoomType


class RoomTypeForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = RoomType
        fields = ["name", "code", "description", "base_price", "capacity"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean_capacity(self):
        capacity = self.cleaned_data["capacity"]
        if capacity < 1:
            raise forms.ValidationError("A room must hold at least one guest.")
        return capacity


class RoomForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Room
        fields = ["number", "floor", "room_type", "status", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def clean_number(self):
        return self.cleaned_data["number"].strip()

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        # Guard against a room being pulled out from under a guest.
        if status and self.instance.pk and status != Room.Status.OCCUPIED:
            from reservations.models import Reservation

            in_house = Reservation.objects.filter(
                room=self.instance, status=Reservation.Status.CHECKED_IN
            ).first()
            if in_house:
                self.add_error(
                    "status",
                    f"{self.instance} is occupied by {in_house.guest.full_name} "
                    f"({in_house.reference}). Check them out first.",
                )
        return cleaned
Improve room form documentation and validation clarity
