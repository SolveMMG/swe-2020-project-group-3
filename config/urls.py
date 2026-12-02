"""Top-level URL routing."""

from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("rooms/", include("rooms.urls")),
    path("guests/", include("guests.urls")),
    path("reservations/", include("reservations.urls")),
    path("housekeeping/", include("housekeeping.urls")),
    path("billing/", include("billing.urls")),
    path("analytics/", include("analytics.urls")),
    path("", RedirectView.as_view(pattern_name="analytics:dashboard"), name="home"),
]
