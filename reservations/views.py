"""Reservation lifecycle: book, edit, cancel, check in, check out."""

from datetime import date, timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.permissions import any_staff_required, front_desk_required
from analytics import ml_service
from billing.services import build_invoice_for_stay
from housekeeping.models import HousekeepingTask
from reservations.forms import (
    AvailabilitySearchForm,
    CancelReservationForm,
    CheckInForm,
    ReservationForm,
)
from reservations.models import Reservation, count_available_rooms
from rooms.models import Room, RoomType


@any_staff_required
def reservation_list(request):
    """All bookings, with status / risk / search filters."""
    reservations = Reservation.objects.select_related("guest", "room_type", "room")

    status = request.GET.get("status", "")
    risk = request.GET.get("risk", "")
    search = request.GET.get("q", "").strip()
    scope = request.GET.get("scope", "")

    if status:
        reservations = reservations.filter(status=status)
    if scope == "upcoming":
        reservations = reservations.filter(check_in__gte=date.today())
    elif scope == "in_house":
        reservations = reservations.in_house()
    if search:
        reservations = reservations.filter(
            Q(reference__icontains=search)
            | Q(guest__first_name__icontains=search)
            | Q(guest__last_name__icontains=search)
            | Q(guest__id_number__icontains=search)
        )
    if risk == "high":
        reservations = reservations.filter(
            cancellation_risk__gte=ml_service.RISK_HIGH_THRESHOLD
        )
    elif risk == "medium":
        reservations = reservations.filter(
            cancellation_risk__gte=ml_service.RISK_MEDIUM_THRESHOLD,
            cancellation_risk__lt=ml_service.RISK_HIGH_THRESHOLD,
        )
    elif risk == "low":
        reservations = reservations.filter(
            cancellation_risk__lt=ml_service.RISK_MEDIUM_THRESHOLD
        )

    page = Paginator(reservations, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "reservations/reservation_list.html",
        {
            "page_obj": page,
            "reservations": page.object_list,
            "statuses": Reservation.Status.choices,
            "selected_status": status,
            "selected_risk": risk,
            "selected_scope": scope,
            "search": search,
            "total": Reservation.objects.count(),
        },
    )


@any_staff_required
def reservation_detail(request, pk: int):
    reservation = get_object_or_404(
        Reservation.objects.select_related("guest", "room_type", "room"), pk=pk
    )
    invoice = getattr(reservation, "invoice", None)
    return render(
        request,
        "reservations/reservation_detail.html",
        {
            "reservation": reservation,
            "invoice": invoice,
            "tasks": reservation.housekeeping_tasks.select_related("room").all(),
        },
    )


@front_desk_required
def reservation_create(request):
    initial = {}
    if request.GET.get("guest"):
        initial["guest"] = request.GET["guest"]

    form = ReservationForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        reservation = form.save()
        # Score the brand-new booking straight away so the risk badge is
        # populated the first time anyone looks at it.
        ml_service.score_reservation(reservation)
        band = reservation.risk_band
        if band == "high":
            messages.warning(
                request,
                f"Booking {reservation.reference} created, but the model rates it "
                f"{reservation.risk_percent}% likely to cancel. Consider asking for a deposit.",
            )
        else:
            messages.success(request, f"Booking {reservation.reference} created.")
        return redirect("reservations:detail", pk=reservation.pk)

    return render(
        request,
        "reservations/reservation_form.html",
        {"form": form, "title": "New reservation"},
    )


@front_desk_required
def reservation_edit(request, pk: int):
    reservation = get_object_or_404(Reservation, pk=pk)
    form = ReservationForm(request.POST or None, instance=reservation)
    if request.method == "POST" and form.is_valid():
        reservation = form.save()
        # Re-score: the edit may have changed lead time, rate or party size.
        ml_service.score_reservation(reservation)
        messages.success(request, f"Booking {reservation.reference} updated.")
        return redirect("reservations:detail", pk=reservation.pk)
    return render(
        request,
        "reservations/reservation_form.html",
        {
            "form": form,
            "title": f"Edit {reservation.reference}",
            "reservation": reservation,
        },
    )


@front_desk_required
def reservation_cancel(request, pk: int):
    reservation = get_object_or_404(Reservation, pk=pk)
    if not reservation.can_cancel:
        messages.error(
            request,
            f"{reservation.reference} is {reservation.get_status_display().lower()} "
            "and can no longer be cancelled.",
        )
        return redirect("reservations:detail", pk=pk)

    form = CancelReservationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        reservation.cancel(form.cleaned_data.get("reason", ""))
        messages.success(request, f"Booking {reservation.reference} cancelled.")
        return redirect("reservations:detail", pk=pk)

    return render(
        request,
        "reservations/reservation_cancel.html",
        {"reservation": reservation, "form": form},
    )


@front_desk_required
@transaction.atomic
def check_in(request, pk: int):
    """Assign a physical room and mark the guest in-house."""
    reservation = get_object_or_404(Reservation, pk=pk)

    if not reservation.can_check_in:
        messages.error(
            request,
            f"{reservation.reference} is {reservation.get_status_display().lower()}; "
            "it cannot be checked in.",
        )
        return redirect("reservations:detail", pk=pk)

    form = CheckInForm(request.POST or None, reservation=reservation)
    if request.method == "POST" and form.is_valid():
        room = form.cleaned_data["room"]
        reservation.room = room
        reservation.status = Reservation.Status.CHECKED_IN
        reservation.checked_in_at = timezone.now()
        reservation.save()

        room.status = Room.Status.OCCUPIED
        room.save(update_fields=["status"])

        messages.success(
            request,
            f"{reservation.guest.full_name} checked in to {room}.",
        )
        return redirect("reservations:detail", pk=pk)

    return render(
        request,
        "reservations/check_in.html",
        {"reservation": reservation, "form": form},
    )


@front_desk_required
@transaction.atomic
def check_out(request, pk: int):
    """
    Depart the guest: build the invoice, free the room for cleaning and raise
    a housekeeping task.
    """
    reservation = get_object_or_404(Reservation, pk=pk)

    if not reservation.can_check_out:
        messages.error(
            request, f"{reservation.reference} is not currently checked in."
        )
        return redirect("reservations:detail", pk=pk)

    if request.method == "POST":
        invoice = build_invoice_for_stay(reservation)

        reservation.status = Reservation.Status.CHECKED_OUT
        reservation.checked_out_at = timezone.now()
        reservation.save()

        room = reservation.room
        if room:
            room.status = Room.Status.CLEANING
            room.save(update_fields=["status"])
            HousekeepingTask.objects.create(
                room=room,
                reservation=reservation,
                kind=HousekeepingTask.Kind.DEPARTURE_CLEAN,
                priority=(
                    HousekeepingTask.Priority.HIGH
                    if Reservation.objects.arriving_on(date.today())
                    .filter(room_type=reservation.room_type)
                    .exists()
                    else HousekeepingTask.Priority.NORMAL
                ),
                notes=f"Departure clean after {reservation.reference}.",
            )

        # A completed stay makes this a returning guest next time.
        guest = reservation.guest
        if not guest.is_repeated_guest:
            guest.is_repeated_guest = True
            guest.save(update_fields=["is_repeated_guest"])

        messages.success(
            request,
            f"{reservation.guest.full_name} checked out. Invoice {invoice.number} "
            f"raised for {invoice.total}.",
        )
        return redirect("billing:invoice_detail", pk=invoice.pk)

    return render(request, "reservations/check_out.html", {"reservation": reservation})


@front_desk_required
def arrivals_departures(request):
    """The front desk's daily worklist."""
    day_string = request.GET.get("date")
    try:
        day = date.fromisoformat(day_string) if day_string else date.today()
    except ValueError:
        day = date.today()

    return render(
        request,
        "reservations/arrivals_departures.html",
        {
            "day": day,
            "previous_day": day - timedelta(days=1),
            "next_day": day + timedelta(days=1),
            "arrivals": Reservation.objects.arriving_on(day).select_related(
                "guest", "room_type", "room"
            ),
            "departures": Reservation.objects.departing_on(day).select_related(
                "guest", "room_type", "room"
            ),
            "in_house": Reservation.objects.in_house().select_related(
                "guest", "room_type", "room"
            ),
        },
    )


@any_staff_required
def availability(request):
    """How many rooms of each type are free over a date range."""
    form = AvailabilitySearchForm(request.GET or None)
    rows = []
    check_in = check_out = None

    if request.GET and form.is_valid():
        check_in = form.cleaned_data["check_in"]
        check_out = form.cleaned_data["check_out"]
    elif not request.GET:
        check_in = date.today()
        check_out = check_in + timedelta(days=1)
        form = AvailabilitySearchForm(
            initial={"check_in": check_in, "check_out": check_out}
        )

    if check_in and check_out:
        for room_type in RoomType.objects.annotate(total=Count("rooms")):
            free = count_available_rooms(room_type, check_in, check_out)
            rows.append(
                {
                    "room_type": room_type,
                    "total": room_type.total,
                    "free": max(free, 0),
                    "booked": room_type.total - max(free, 0),
                }
            )

    return render(
        request,
        "reservations/availability.html",
        {
            "form": form,
            "rows": rows,
            "check_in": check_in,
            "check_out": check_out,
            "nights": (check_out - check_in).days if check_in and check_out else 0,
        },
    )
