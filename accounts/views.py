"""Authentication and staff administration."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import get_object_or_404, redirect, render

from accounts.forms import StaffForm, StaffLoginForm
from accounts.models import Role
from accounts.permissions import manager_required


class StaffLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = StaffLoginForm
    redirect_authenticated_user = True


class StaffLogoutView(LogoutView):
    pass


@login_required
def profile(request):
    """The signed-in user's own details."""
    return render(request, "accounts/profile.html", {"staff_user": request.user})


@manager_required
def staff_list(request):
    staff = (
        User.objects.all()
        .prefetch_related("groups", "staff_profile")
        .order_by("username")
    )
    return render(
        request, "accounts/staff_list.html", {"staff": staff, "roles": Role.CHOICES}
    )


@manager_required
def staff_create(request):
    form = StaffForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        messages.success(request, f"Staff account '{user.username}' created.")
        return redirect("accounts:staff_list")
    return render(
        request, "accounts/staff_form.html", {"form": form, "title": "Add staff member"}
    )


@manager_required
def staff_edit(request, pk: int):
    user = get_object_or_404(User, pk=pk)
    form = StaffForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Staff account '{user.username}' updated.")
        return redirect("accounts:staff_list")
    return render(
        request,
        "accounts/staff_form.html",
        {"form": form, "title": f"Edit {user.username}", "staff_user": user},
    )
