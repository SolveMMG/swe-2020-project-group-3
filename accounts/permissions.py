"""
Role-based access decorators and mixins.

Every view in the project is protected by one of these, so that a
receptionist cannot open the revenue dashboard and a housekeeper cannot edit
reservations. They redirect with a friendly message rather than showing a bare
403, because the people using this are hotel staff, not developers.
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect

from accounts.models import Role, in_role


def role_required(*roles: str):
    """View decorator: allow only users in one of *roles* (superusers always)."""

    def decorator(view):
        # @wraps keeps the view's name and docstring, which Django's URL
        # resolver and error pages report back when something goes wrong.
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not in_role(request.user, *roles):
                messages.error(
                    request,
                    "You do not have permission to open that page. "
                    f"It is restricted to: {', '.join(roles)}.",
                )
                return redirect("analytics:dashboard")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


class RoleRequiredMixin:
    """Class-based-view equivalent of :func:`role_required`."""

    #: Roles permitted to reach the view. Empty means any signed-in user.
    allowed_roles: tuple[str, ...] = ()

    def dispatch(self, request, *args, **kwargs):
        """Check the role before the view runs, redirecting if it fails."""
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if self.allowed_roles and not in_role(request.user, *self.allowed_roles):
            messages.error(
                request,
                "You do not have permission to open that page. "
                f"It is restricted to: {', '.join(self.allowed_roles)}.",
            )
            return redirect("analytics:dashboard")
        return super().dispatch(request, *args, **kwargs)


# Convenience shorthands used across the project.
manager_required = role_required(Role.MANAGER)
front_desk_required = role_required(Role.MANAGER, Role.RECEPTIONIST)
housekeeping_required = role_required(Role.MANAGER, Role.HOUSEKEEPING)
any_staff_required = role_required(*Role.ALL)
