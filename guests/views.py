"""Guest registration and history."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import any_staff_required, front_desk_required
from guests.forms import GuestForm
from guests.models import Guest


@any_staff_required
def guest_list(request):
    guests = Guest.objects.all()
    search = request.GET.get("q", "").strip()
    if search:
        guests = guests.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(email__icontains=search)
            | Q(phone__icontains=search)
            | Q(id_number__icontains=search)
        )

    page = Paginator(guests, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "guests/guest_list.html",
        {"page_obj": page, "guests": page.object_list, "search": search,
         "total": Guest.objects.count()},
    )


@any_staff_required
def guest_detail(request, pk: int):
    guest = get_object_or_404(Guest, pk=pk)
    reservations = guest.reservations.select_related("room_type", "room").order_by(
        "-check_in"
    )
    return render(
        request,
        "guests/guest_detail.html",
        {"guest": guest, "reservations": reservations},
    )


@front_desk_required
def guest_create(request):
    form = GuestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        guest = form.save()
        messages.success(request, f"Guest {guest.full_name} registered.")
        # Coming from "new reservation"? Go straight back to it.
        if request.GET.get("next") == "reservation":
            return redirect(f"/reservations/new/?guest={guest.pk}")
        return redirect("guests:detail", pk=guest.pk)
    return render(
        request, "guests/guest_form.html", {"form": form, "title": "Register guest"}
    )


@front_desk_required
def guest_edit(request, pk: int):
    guest = get_object_or_404(Guest, pk=pk)
    form = GuestForm(request.POST or None, instance=guest)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{guest.full_name} updated.")
        return redirect("guests:detail", pk=guest.pk)
    return render(
        request,
        "guests/guest_form.html",
        {"form": form, "title": f"Edit {guest.full_name}", "guest": guest},
    )
