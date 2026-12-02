"""Manager dashboard and the machine-learning pages."""

import json
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import render

from accounts.models import Role
from accounts.permissions import any_staff_required, manager_required, role_required
from analytics import ml_service
from billing.models import Invoice, Payment
from guests.models import Guest
from housekeeping.models import HousekeepingTask
from reservations.models import Reservation
from rooms.models import Room, RoomType


def _revenue_this_month(today: date) -> Decimal:
    """Payments actually received since the first of the month."""
    first = today.replace(day=1)
    total = Payment.objects.filter(received_at__date__gte=first).aggregate(
        total=Sum("amount")
    )["total"]
    return total or Decimal("0")


def _cancellation_rate() -> float:
    """Share of all bookings ever taken that were cancelled or no-showed."""
    total = Reservation.objects.count()
    if not total:
        return 0.0
    cancelled = Reservation.objects.filter(
        status__in=[Reservation.Status.CANCELLED, Reservation.Status.NO_SHOW]
    ).count()
    return round(cancelled / total * 100, 1)


@any_staff_required
def dashboard(request):
    """
    The manager's single view of the hotel.

    Receptionists and housekeepers can open it too -- the template hides the
    revenue panels from them -- because the arrivals and room-status counts
    are useful to everybody on shift.
    """
    today = date.today()

    total_rooms = Room.objects.count()
    occupied = Room.objects.filter(status=Room.Status.OCCUPIED).count()
    occupancy_percent = round(occupied / total_rooms * 100, 1) if total_rooms else 0.0

    rooms_by_status = {
        row["status"]: row["n"]
        for row in Room.objects.values("status").annotate(n=Count("id"))
    }

    arrivals = Reservation.objects.arriving_on(today).select_related("guest", "room_type")
    departures = Reservation.objects.departing_on(today).select_related(
        "guest", "room_type", "room"
    )

    # Worst-first list of upcoming bookings the model is uneasy about. This
    # uses the medium threshold rather than the high one so the panel shows a
    # real worklist; each row still carries its own colour-coded band.
    attention = (
        Reservation.objects.active()
        .filter(
            check_in__gte=today,
            cancellation_risk__gte=ml_service.RISK_MEDIUM_THRESHOLD,
        )
        .select_related("guest", "room_type")
        .order_by("-cancellation_risk")[:8]
    )

    upcoming = Reservation.objects.active().filter(
        check_in__gte=today, check_in__lt=today + timedelta(days=30)
    )

    # 30-day occupancy forecast, shared by the chart and the staffing summary.
    forecast = ml_service.forecast_occupancy(days=30, start=today)

    chart_data = {
        "labels": [row["date"].strftime("%d %b") for row in forecast],
        "predicted": [row["predicted_rooms"] for row in forecast],
        "confirmed": [row["confirmed_rooms"] for row in forecast],
        "capacity": total_rooms,
        "housekeepers": [row["staffing"]["housekeepers"] for row in forecast],
        "front_desk": [row["staffing"]["front_desk"] for row in forecast],
    }

    # One tidy list for both the doughnut chart and the legend table, so the
    # template never has to dig a value out of a dict by key.
    room_status_rows = [
        {
            "value": value,
            "label": label,
            "count": rooms_by_status.get(value, 0),
            "colour": Room.STATUS_COLOURS.get(value, "secondary"),
        }
        for value, label in Room.Status.choices
    ]
    status_chart = {
        "labels": [row["label"] for row in room_status_rows],
        "values": [row["count"] for row in room_status_rows],
    }

    return render(
        request,
        "analytics/dashboard.html",
        {
            "today": today,
            "total_rooms": total_rooms,
            "occupied_rooms": occupied,
            "occupancy_percent": occupancy_percent,
            "rooms_by_status": rooms_by_status,
            "room_status_rows": room_status_rows,
            "arrivals": arrivals,
            "departures": departures,
            "in_house_count": Reservation.objects.in_house().count(),
            "revenue_this_month": _revenue_this_month(today),
            "outstanding": sum(
                (inv.balance for inv in Invoice.objects.exclude(status=Invoice.Status.VOID)),
                Decimal("0"),
            ),
            "cancellation_rate": _cancellation_rate(),
            "attention": attention,
            "attention_count": Reservation.objects.active()
            .filter(
                check_in__gte=today,
                cancellation_risk__gte=ml_service.RISK_MEDIUM_THRESHOLD,
            )
            .count(),
            "high_risk_count": Reservation.objects.high_risk()
            .filter(check_in__gte=today)
            .count(),
            "expected_revenue_30d": ml_service.expected_revenue(upcoming),
            "upcoming_count": upcoming.count(),
            "open_tasks": HousekeepingTask.objects.exclude(
                status=HousekeepingTask.Status.DONE
            ).count(),
            "guest_count": Guest.objects.count(),
            "forecast": forecast[:7],
            "chart_data": json.dumps(chart_data),
            "status_chart": json.dumps(status_chart),
            "models_available": ml_service.models_available(),
        },
    )


@any_staff_required
def high_risk_bookings(request):
    """Follow-up list: upcoming bookings the model expects to fall through."""
    today = date.today()
    bookings = (
        Reservation.objects.active()
        .filter(check_in__gte=today, cancellation_risk__isnull=False)
        .select_related("guest", "room_type")
        .order_by("-cancellation_risk")
    )

    # "attention" is the default because it is the operationally useful list:
    # everything the model rates above the medium threshold, worst first. A
    # strict high-only filter is often very short, which makes a real worklist
    # look empty rather than reassuring.
    band = request.GET.get("band", "attention")
    if band == "attention":
        bookings = bookings.filter(
            cancellation_risk__gte=ml_service.RISK_MEDIUM_THRESHOLD
        )
    elif band == "high":
        bookings = bookings.filter(cancellation_risk__gte=ml_service.RISK_HIGH_THRESHOLD)
    elif band == "medium":
        bookings = bookings.filter(
            cancellation_risk__gte=ml_service.RISK_MEDIUM_THRESHOLD,
            cancellation_risk__lt=ml_service.RISK_HIGH_THRESHOLD,
        )

    at_risk_value = ml_service.expected_revenue(bookings)
    gross_value = sum(
        ((b.predicted_adr or b.rate_per_night) * b.nights for b in bookings),
        Decimal("0"),
    )

    return render(
        request,
        "analytics/high_risk.html",
        {
            "bookings": bookings,
            "band": band,
            "count": bookings.count(),
            "gross_value": gross_value,
            "at_risk_value": gross_value - at_risk_value,
            "thresholds": {
                "medium": ml_service.RISK_MEDIUM_THRESHOLD,
                "high": ml_service.RISK_HIGH_THRESHOLD,
            },
            "models_available": ml_service.models_available(),
        },
    )


@any_staff_required
def occupancy_forecast(request):
    """30-day occupancy chart plus the day-by-day staffing rota."""
    today = date.today()
    try:
        days = max(7, min(int(request.GET.get("days", 30)), 90))
    except (TypeError, ValueError):
        days = 30

    forecast = ml_service.forecast_occupancy(days=days, start=today)
    total_rooms = Room.objects.exclude(status=Room.Status.MAINTENANCE).count()

    chart_data = {
        "labels": [row["date"].strftime("%d %b") for row in forecast],
        "predicted": [row["predicted_rooms"] for row in forecast],
        "confirmed": [row["confirmed_rooms"] for row in forecast],
        "seasonal": [row["seasonal_rooms"] for row in forecast],
        "capacity": total_rooms,
        "housekeepers": [row["staffing"]["housekeepers"] for row in forecast],
        "front_desk": [row["staffing"]["front_desk"] for row in forecast],
        "maintenance": [row["staffing"]["maintenance"] for row in forecast],
    }

    average_rate = (
        round(sum(r["occupancy_rate"] for r in forecast) / len(forecast), 1)
        if forecast
        else 0.0
    )
    peak = max(forecast, key=lambda r: r["predicted_rooms"]) if forecast else None

    return render(
        request,
        "analytics/forecast.html",
        {
            "forecast": forecast,
            "days": days,
            "total_rooms": total_rooms,
            "chart_data": json.dumps(chart_data),
            "average_rate": average_rate,
            "peak": peak,
            "peak_staff": max((r["staffing"]["total_staff"] for r in forecast), default=0),
            "models_available": ml_service.models_available(),
            "metadata": ml_service.model_metadata(),
        },
    )


@manager_required
def revenue_report(request):
    """Revenue actually taken versus what the models expect."""
    today = date.today()
    first_of_month = today.replace(day=1)

    # Payments received per day this month, for the chart.
    daily = (
        Payment.objects.filter(received_at__date__gte=first_of_month)
        .values("received_at__date")
        .annotate(total=Sum("amount"))
        .order_by("received_at__date")
    )
    revenue_chart = {
        "labels": [row["received_at__date"].strftime("%d %b") for row in daily],
        "values": [float(row["total"]) for row in daily],
    }

    by_room_type = (
        Reservation.objects.filter(status=Reservation.Status.CHECKED_OUT)
        .values("room_type__name")
        .annotate(bookings=Count("id"), average_rate=Avg("rate_per_night"))
        .order_by("-bookings")
    )

    upcoming = Reservation.objects.active().filter(
        check_in__gte=today, check_in__lt=today + timedelta(days=30)
    )

    return render(
        request,
        "analytics/revenue.html",
        {
            "today": today,
            "revenue_this_month": _revenue_this_month(today),
            "outstanding": sum(
                (inv.balance for inv in Invoice.objects.exclude(status=Invoice.Status.VOID)),
                Decimal("0"),
            ),
            "expected_revenue_30d": ml_service.expected_revenue(upcoming),
            "gross_revenue_30d": sum(
                ((r.predicted_adr or r.rate_per_night) * r.nights for r in upcoming),
                Decimal("0"),
            ),
            "upcoming_count": upcoming.count(),
            "by_room_type": by_room_type,
            "revenue_chart": json.dumps(revenue_chart),
            "invoices_unpaid": Invoice.objects.filter(
                status__in=[Invoice.Status.UNPAID, Invoice.Status.PART_PAID]
            ).count(),
            "models_available": ml_service.models_available(),
        },
    )


@manager_required
def model_info(request):
    """What is loaded, how it scored and when it was trained."""
    metadata = ml_service.model_metadata()
    return render(
        request,
        "analytics/model_info.html",
        {
            "metadata": metadata,
            "models_available": ml_service.models_available(),
            "cancellation": metadata.get("cancellation", {}),
            "adr": metadata.get("adr", {}),
            "occupancy": metadata.get("occupancy", {}),
            "cleaning_report": metadata.get("cleaning_report", {}),
            "staffing_rules": metadata.get("staffing_rules", {}),
            "hotel_profile": ml_service.HOTEL_PROFILE,
        },
    )
