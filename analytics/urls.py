from django.urls import path

from analytics import views

app_name = "analytics"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("high-risk/", views.high_risk_bookings, name="high_risk"),
    path("forecast/", views.occupancy_forecast, name="forecast"),
    path("revenue/", views.revenue_report, name="revenue"),
    path("models/", views.model_info, name="model_info"),
]
