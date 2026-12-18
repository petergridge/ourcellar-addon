from help.models import UserRole


def active_cellar_role(request):
    roles = []
    active_role = getattr(request, "active_cellar_role", None)
    if request.user.is_authenticated:
        role_names = ("Read Only", "Full Access", "Admin") if request.user.is_staff else ("Read Only", "Full Access")
        roles = [
            user_role.role
            for user_role in UserRole.objects.filter(
                user=request.user,
                role__namespace="cellar",
                role__name__in=role_names,
            ).select_related("role").order_by("role__name")
        ]
    return {
        "active_cellar_role": active_role,
        "cellar_access_roles": roles,
        "is_admin_staff": bool(request.user.is_authenticated and request.user.is_staff),
        "can_manage_cellar": bool(active_role and (active_role.name == "Full Access" or (active_role.name == "Admin" and request.user.is_staff))),
    }