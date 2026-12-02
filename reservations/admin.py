from django.contrib import admin

from reservations.models import Reservation


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = [
        "reference", "guest", "room_type", "check_in", "check_out",
        "status", "cancellation_risk",
    ]
    list_filter = ["status", "room_type", "market_segment", "deposit_type"]
    search_fields = ["reference", "guest__first_name", "guest__last_name"]
    date_hierarchy = "check_in"
    readonly_fields = ["reference", "cancellation_risk", "predicted_adr", "risk_scored_at"]
