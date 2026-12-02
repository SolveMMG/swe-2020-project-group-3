"""Housekeeping queue and task actions."""

from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import housekeeping_required, manager_required
from housekeeping.forms import AssignTaskForm, HousekeepingTaskForm
from housekeeping.models import HousekeepingTask
from rooms.models import Room


@housekeeping_required
def task_list(request):
    """
    The cleaning queue.

    Housekeepers see their own jobs first by default; managers see everything.
    """
    tasks = HousekeepingTask.objects.select_related(
        "room", "room__room_type", "assigned_to", "reservation"
    )

    status = request.GET.get("status", "open")
    assigned = request.GET.get("assigned", "")

    if status == "open":
        tasks = tasks.exclude(status=HousekeepingTask.Status.DONE)
    elif status:
        tasks = tasks.filter(status=status)

    if assigned == "me":
        tasks = tasks.filter(assigned_to=request.user)
    elif assigned == "none":
        tasks = tasks.filter(assigned_to__isnull=True)

    counts = {
        row["status"]: row["n"]
        for row in HousekeepingTask.objects.values("status").annotate(n=Count("id"))
    }

    return render(
        request,
        "housekeeping/task_list.html",
        {
            "tasks": tasks,
            "statuses": HousekeepingTask.Status.choices,
            "selected_status": status,
            "selected_assigned": assigned,
            "counts": counts,
            "assign_form": AssignTaskForm(),
            "rooms_cleaning": Room.objects.filter(status=Room.Status.CLEANING).count(),
        },
    )


@housekeeping_required
def task_detail(request, pk: int):
    task = get_object_or_404(
        HousekeepingTask.objects.select_related("room", "assigned_to", "reservation"),
        pk=pk,
    )
    return render(request, "housekeeping/task_detail.html", {"task": task})


@manager_required
def task_create(request):
    form = HousekeepingTaskForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        messages.success(request, f"Task raised for {task.room}.")
        return redirect("housekeeping:list")
    return render(
        request,
        "housekeeping/task_form.html",
        {"form": form, "title": "Raise housekeeping task"},
    )


@housekeeping_required
def task_assign(request, pk: int):
    task = get_object_or_404(HousekeepingTask, pk=pk)
    if request.method != "POST":
        return redirect("housekeeping:list")

    form = AssignTaskForm(request.POST)
    if form.is_valid():
        task.assigned_to = form.cleaned_data["assigned_to"]
        if task.assigned_to and task.status == HousekeepingTask.Status.PENDING:
            task.status = HousekeepingTask.Status.IN_PROGRESS
        task.save(update_fields=["assigned_to", "status"])
        who = task.assigned_to.get_full_name() or task.assigned_to.username if task.assigned_to else "nobody"
        messages.success(request, f"{task} assigned to {who}.")
    else:
        messages.error(request, "Could not assign that task.")
    return redirect(request.POST.get("next") or "housekeeping:list")


@housekeeping_required
def task_start(request, pk: int):
    task = get_object_or_404(HousekeepingTask, pk=pk)
    if request.method == "POST" and task.status == HousekeepingTask.Status.PENDING:
        task.status = HousekeepingTask.Status.IN_PROGRESS
        if task.assigned_to is None:
            task.assigned_to = request.user
        task.save(update_fields=["status", "assigned_to"])
        messages.success(request, f"Started {task}.")
    return redirect(request.POST.get("next") or "housekeeping:list")


@housekeeping_required
def task_complete(request, pk: int):
    """Mark done, which releases the room back to Available."""
    task = get_object_or_404(HousekeepingTask, pk=pk)

    if request.method != "POST":
        return redirect("housekeeping:detail", pk=pk)

    if task.status == HousekeepingTask.Status.DONE:
        messages.info(request, "That task was already completed.")
    else:
        task.mark_done(user=request.user)
        messages.success(
            request, f"{task.room} cleaned and returned to the available pool."
        )
    return redirect(request.POST.get("next") or "housekeeping:list")
