from django.urls import path

from housekeeping import views

app_name = "housekeeping"

urlpatterns = [
    path("", views.task_list, name="list"),
    path("new/", views.task_create, name="create"),
    path("<int:pk>/", views.task_detail, name="detail"),
    path("<int:pk>/assign/", views.task_assign, name="assign"),
    path("<int:pk>/start/", views.task_start, name="start"),
    path("<int:pk>/complete/", views.task_complete, name="complete"),
]
