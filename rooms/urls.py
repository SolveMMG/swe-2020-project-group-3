from django.urls import path

from rooms import views

app_name = "rooms"

urlpatterns = [
    path("", views.room_list, name="list"),
    path("new/", views.room_create, name="create"),
    path("<int:pk>/", views.room_detail, name="detail"),
    path("<int:pk>/edit/", views.room_edit, name="edit"),
    path("<int:pk>/delete/", views.room_delete, name="delete"),
    path("types/", views.room_type_list, name="type_list"),
    path("types/new/", views.room_type_create, name="type_create"),
    path("types/<int:pk>/edit/", views.room_type_edit, name="type_edit"),
]
Add documentation to room URL routing configuration
