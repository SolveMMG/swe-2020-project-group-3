"""
Invoice construction.

Kept out of the views so that check-out, the seed command and the tests all
build a bill the same way.
"""

from decimal import Decimal

from billing.models import Invoice, InvoiceItem

#: Per-night charge added when the booking includes a meal plan.
MEAL_RATES = {
    "BB": Decimal("0.00"),  # breakfast is included in the room rate
    "HB": Decimal("1200.00"),
    "FB": Decimal("2200.00"),
    "SC": Decimal("0.00"),
}

#: Per-night charge per reserved parking space.
PARKING_RATE_PER_NIGHT = Decimal("300.00")


def build_invoice_for_stay(reservation) -> Invoice:
    """
    Create (or return) the invoice for a completed stay.

    The bill is accommodation plus any extras the booking implies. Called at
    check-out; if an invoice already exists it is returned untouched so that
    re-running check-out cannot double-charge a guest.
    """
    existing = Invoice.objects.filter(reservation=reservation).first()
    if existing:
        return existing

    invoice = Invoice.objects.create(reservation=reservation)
    nights = reservation.nights

    InvoiceItem.objects.create(
        invoice=invoice,
        category=InvoiceItem.Category.ACCOMMODATION,
        description=(
            f"{reservation.room_type.name} - {nights} night"
            f"{'s' if nights != 1 else ''}"
            + (f" (Room {reservation.room.number})" if reservation.room else "")
        ),
        quantity=Decimal(nights),
        unit_price=reservation.rate_per_night,
    )

    meal_rate = MEAL_RATES.get(reservation.meal, Decimal("0.00"))
    if meal_rate > 0:
        InvoiceItem.objects.create(
            invoice=invoice,
            category=InvoiceItem.Category.MEALS,
            description=(
                f"{reservation.get_meal_display()} - "
                f"{reservation.total_guests} guest(s) x {nights} night(s)"
            ),
            quantity=Decimal(nights * reservation.total_guests),
            unit_price=meal_rate,
        )

    if reservation.required_car_parking_spaces:
        InvoiceItem.objects.create(
            invoice=invoice,
            category=InvoiceItem.Category.PARKING,
            description=(
                f"Parking - {reservation.required_car_parking_spaces} space(s) "
                f"x {nights} night(s)"
            ),
            quantity=Decimal(nights * reservation.required_car_parking_spaces),
            unit_price=PARKING_RATE_PER_NIGHT,
        )

    invoice.refresh_status()
    return invoice
