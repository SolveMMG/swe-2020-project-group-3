from django.contrib import admin

from rooms.models import Room, RoomType


@admin.register(RoomType)
class RoomTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "base_price", "capacity", "room_count"]
    search_fields = ["name", "code"]


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ["number", "floor", "room_type", "status"]
    list_filter = ["status", "room_type", "floor"]
    search_fields = ["number"]
Improve documentation of room administration features
