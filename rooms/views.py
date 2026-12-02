"""Room and room-type management."""

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.models import Role
from accounts.permissions import any_staff_required, manager_required
from rooms.forms import RoomForm, RoomTypeForm
from rooms.models import Room, RoomType


@any_staff_required
def room_list(request):
    """All rooms, filterable by status and type."""
    rooms = Room.objects.select_related("room_type")

    status = request.GET.get("status", "")
    room_type = request.GET.get("type", "")
    search = request.GET.get("q", "").strip()

    if status:
        rooms = rooms.filter(status=status)
    if room_type:
        rooms = rooms.filter(room_type_id=room_type)
    if search:
        rooms = rooms.filter(Q(number__icontains=search) | Q(notes__icontains=search))

    counts = {
        row["status"]: row["n"]
        for row in Room.objects.values("status").annotate(n=Count("id"))
    }
    # Pre-resolved so the template can just loop, rather than look up by key.
    status_rows = [
        {"value": value, "label": label, "count": counts.get(value, 0),
         "colour": Room.STATUS_COLOURS.get(value, "secondary")}
        for value, label in Room.Status.choices
    ]

    return render(
        request,
        "rooms/room_list.html",
        {
            "rooms": rooms,
            "room_types": RoomType.objects.all(),
            "statuses": Room.Status.choices,
            "status_rows": status_rows,
            "total_rooms": Room.objects.count(),
            "selected_status": status,
            "selected_type": room_type,
            "search": search,
        },
    )


@any_staff_required
def room_detail(request, pk: int):
    room = get_object_or_404(Room.objects.select_related("room_type"), pk=pk)
    reservations = room.reservations.select_related("guest").order_by("-check_in")[:10]
    tasks = room.housekeeping_tasks.order_by("-created_at")[:10]
    return render(
        request,
        "rooms/room_detail.html",
        {"room": room, "reservations": reservations, "tasks": tasks},
    )


@manager_required
def room_create(request):
    form = RoomForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        room = form.save()
        messages.success(request, f"{room} added.")
        return redirect("rooms:list")
    return render(request, "rooms/room_form.html", {"form": form, "title": "Add room"})


@manager_required
def room_edit(request, pk: int):
    room = get_object_or_404(Room, pk=pk)
    form = RoomForm(request.POST or None, instance=room)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{room} updated.")
        return redirect("rooms:detail", pk=room.pk)
    return render(
        request, "rooms/room_form.html", {"form": form, "title": f"Edit {room}", "room": room}
    )


@manager_required
def room_delete(request, pk: int):
    room = get_object_or_404(Room, pk=pk)
    if request.method == "POST":
        if room.reservations.exists():
            messages.error(
                request,
                f"{room} has reservations against it and cannot be deleted. "
                "Set it to Maintenance instead.",
            )
            return redirect("rooms:detail", pk=room.pk)
        label = str(room)
        room.delete()
        messages.success(request, f"{label} deleted.")
        return redirect("rooms:list")
    return render(request, "rooms/room_confirm_delete.html", {"room": room})


@any_staff_required
def room_type_list(request):
    types = RoomType.objects.annotate(
        total=Count("rooms"),
        available=Count("rooms", filter=Q(rooms__status=Room.Status.AVAILABLE)),
    )
    return render(request, "rooms/room_type_list.html", {"room_types": types})


@manager_required
def room_type_create(request):
    form = RoomTypeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        room_type = form.save()
        messages.success(request, f"Room type '{room_type.name}' added.")
        return redirect("rooms:type_list")
    return render(
        request, "rooms/room_type_form.html", {"form": form, "title": "Add room type"}
    )


@manager_required
def room_type_edit(request, pk: int):
    room_type = get_object_or_404(RoomType, pk=pk)
    form = RoomTypeForm(request.POST or None, instance=room_type)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Room type '{room_type.name}' updated.")
        return redirect("rooms:type_list")
    return render(
        request,
        "rooms/room_type_form.html",
        {"form": form, "title": f"Edit {room_type.name}", "room_type": room_type},
    )
Add explanatory comments to room management views
