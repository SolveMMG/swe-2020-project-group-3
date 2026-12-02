from django.contrib import admin

from guests.models import Guest


@admin.register(Guest)
class GuestAdmin(admin.ModelAdmin):
    list_display = ["full_name", "id_number", "nationality", "phone", "is_repeated_guest"]
    list_filter = ["nationality", "is_repeated_guest", "id_type"]
    search_fields = ["first_name", "last_name", "id_number", "email", "phone"]
