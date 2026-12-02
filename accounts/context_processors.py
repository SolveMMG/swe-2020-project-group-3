"""Make role flags available to every template without repeating the check."""

from accounts.models import Role, in_role, user_role


def user_roles(request):
    user = getattr(request, "user", None)
    if user is None:
        return {}
    return {
        "current_role": user_role(user),
        "is_manager": in_role(user, Role.MANAGER),
        "is_receptionist": in_role(user, Role.MANAGER, Role.RECEPTIONIST),
        "is_housekeeping": in_role(user, Role.MANAGER, Role.HOUSEKEEPING),
    }
