from django.urls import path

from billing import views

app_name = "billing"

urlpatterns = [
    path("", views.invoice_list, name="invoice_list"),
    path("<int:pk>/", views.invoice_detail, name="invoice_detail"),
    path("<int:pk>/print/", views.invoice_print, name="invoice_print"),
    path("<int:pk>/payments/new/", views.payment_create, name="payment_create"),
    path("<int:pk>/items/new/", views.invoice_item_create, name="item_create"),
]
