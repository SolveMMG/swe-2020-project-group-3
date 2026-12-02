"""Reservation, check-in and cancellation forms."""

from datetime import date

from django import forms

from accounts.forms import BootstrapFormMixin
from reservations.models import Reservation, available_rooms
from rooms.models import Room


class ReservationForm(BootstrapFormMixin, forms.ModelForm):
    """
    Create or edit a booking.

    The form deliberately exposes the commercial fields (meal plan, deposit
    type, market segment, customer type) because they are both real hotel data
    *and* inputs to the cancellation model. Lead time is not a field: it is
    derived from the booking date and the arrival date.
    """

    class Meta:
        model = Reservation
        fields = [
            "guest",
            "room_type",
            "booking_date",
            "check_in",
            "check_out",
            "adults",
            "children",
            "babies",
            "meal",
            "deposit_type",
            "market_segment",
            "distribution_channel",
            "customer_type",
            "rate_per_night",
            "required_car_parking_spaces",
            "days_in_waiting_list",
            "special_requests",
            "status",
        ]
        widgets = {
            "booking_date": forms.DateInput(attrs={"type": "date"}),
            "check_in": forms.DateInput(attrs={"type": "date"}),
            "check_out": forms.DateInput(attrs={"type": "date"}),
            "special_requests": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "One request per line, e.g.\nHigh floor\nLate check-in",
                }
            ),
        }
        help_texts = {
            "special_requests": "One per line. The count feeds the cancellation model.",
            "rate_per_night": "Leave blank to use the room type's base price.",
            "days_in_waiting_list": "Days the booking sat on the waiting list before confirmation.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rate_per_night"].required = False
        self.fields["guest"].queryset = self.fields["guest"].queryset.order_by(
            "last_name", "first_name"
        )
        if not self.instance.pk:
            self.fields["booking_date"].initial = date.today()
            # A new booking cannot already be checked in or out.
            self.fields["status"].choices = [
                choice
                for choice in Reservation.Status.choices
                if choice[0]
                in {Reservation.Status.PENDING, Reservation.Status.CONFIRMED}
            ]
        else:
            # Status changes go through the check-in / check-out / cancel
            # actions, which also move the room and raise housekeeping tasks.
            self.fields["status"].disabled = True
            self.fields["status"].help_text = (
                "Use the Check in, Check out and Cancel buttons to change status."
            )

    def clean(self):
        cleaned = super().clean()
        check_in = cleaned.get("check_in")
        check_out = cleaned.get("check_out")

        if check_in and check_out and check_out <= check_in:
            self.add_error(
                "check_out", "Check-out must be at least one night after check-in."
            )

        room_type = cleaned.get("room_type")
        if room_type and not cleaned.get("rate_per_night"):
            cleaned["rate_per_night"] = room_type.base_price

        return cleaned

    def save(self, commit: bool = True) -> Reservation:
        reservation = super().save(commit=False)
        # `booking_changes` is one of the model's features, so count edits.
        if reservation.pk:
            reservation.booking_changes = (reservation.booking_changes or 0) + 1
        if commit:
            reservation.save()
        return reservation


class CheckInForm(BootstrapFormMixin, forms.Form):
    """Pick which physical room the arriving guest gets."""

    room = forms.ModelChoiceField(
        queryset=Room.objects.none(),
        label="Assign room",
        help_text="Only rooms free for the whole stay are listed.",
    )

    def __init__(self, *args, reservation: Reservation, **kwargs):
        super().__init__(*args, **kwargs)
        self.reservation = reservation
        free = available_rooms(
            reservation.room_type,
            reservation.check_in,
            reservation.check_out,
            exclude_pk=reservation.pk,
        ).exclude(status=Room.Status.CLEANING)
        self.fields["room"].queryset = free.select_related("room_type")
        if not free.exists():
            self.fields["room"].help_text = (
                f"No {reservation.room_type.name} is ready. Check the housekeeping "
                "queue, or move the booking to another room type."
            )


class CancelReservationForm(BootstrapFormMixin, forms.Form):
    """
    Confirms a cancellation and optionally records why.

    The reason is free text and optional on purpose: the front desk should
    never be blocked from cancelling because a dropdown has no good match.
    """

    reason = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional. Recorded against the booking.",
    )


class AvailabilitySearchForm(BootstrapFormMixin, forms.Form):
    """The 'what have we got free?' search on the availability page."""

    check_in = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}), initial=date.today
    )
    check_out = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        cleaned = super().clean()
        check_in, check_out = cleaned.get("check_in"), cleaned.get("check_out")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Check-out must be after check-in.")
        return cleaned
