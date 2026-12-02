from django.contrib import admin

from housekeeping.models import HousekeepingTask


@admin.register(HousekeepingTask)
class HousekeepingTaskAdmin(admin.ModelAdmin):
    list_display = ["room", "kind", "status", "priority", "assigned_to", "created_at"]
    list_filter = ["status", "kind", "priority"]
