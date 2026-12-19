from django.http import HttpResponseForbidden
from django.utils.deprecation import MiddlewareMixin

from help.models import UserRole


class CellarRoleMiddleware(MiddlewareMixin):
    admin_only_views = {
        "cellar:product-export", "cellar:product-import",
        "cellar:style-export", "cellar:style-import",
        "cellar:csr-export", "cellar:csr-import",
        "cellar:rack-inventorystocktake", "cellar:rack-inventoryinsurance", "cellar:rack-inventoryused",
    }
    read_only_get_writes = {
        "cellar:cellar-add",
        "cellar:cellar-update",
        "cellar:cellaruser-add",
        "cellar:cellaruser-update",
        "cellar:cellaruser-revoke",
        "cellar:rack-add",
        "cellar:rack-update",
        "cellar:rack-delete",
        "cellar:rack-configure",
        "cellar:rack-configure2",
        "cellar:rack-productview",
        "cellar:request-pick",
        "cellar:request-return",
        "cellar:product-add",
        "cellar:product-update",
        "cellar:product-copy",
        "cellar:product-delete",
        "cellar:style-add",
        "cellar:style-update",
        "cellar:style-delete",
        "cellar:style-import",
        "cellar:product-import",
        "cellar:csr-add",
        "cellar:csr-update",
        "cellar:csr-delete",
        "cellar:csr-import",
        "cellar:purchase-add",
        "cellar:purchse-update",
        "cellar:purchase-delete",
    }
    read_only_allowed_posts = {
        "cellar:cell_info",
        "cellar:request-update",
        "cellar:inventory-reserve",
    }

    def process_request(self, request):
        request.active_cellar_role = None
        if request.user.is_authenticated:
            if request.user.is_staff and not UserRole.objects.filter(
                user=request.user, role__namespace="cellar", role__name="Admin",
            ).exists():
                from cellar.bootstrap import ensure_cellar_roles
                ensure_cellar_roles(request.user)
            user_role = UserRole.objects.filter(
                user=request.user,
                role__namespace="cellar",
                active=True,
            ).select_related("role").first()
            if user_role:
                request.active_cellar_role = user_role.role

    def process_view(self, request, view_func, view_args, view_kwargs):
        role = getattr(request, "active_cellar_role", None)
        view_name = getattr(request.resolver_match, "view_name", "")
        is_admin_mode = request.user.is_authenticated and request.user.is_staff and role and role.name == "Admin"
        if request.user.is_authenticated and (
            view_name in self.admin_only_views or request.resolver_match.namespace == "admin"
        ) and not is_admin_mode:
            return HttpResponseForbidden("Admin access is required.")
        if role and role.name == "Admin" and not request.user.is_staff and view_name != "help:change_role":
            return HttpResponseForbidden("Admin access is required.")
        if not role or role.name != "Read Only":
            return None

        if view_name in {"logout", "main:logout"}:
            return None
        if request.method not in {"GET", "HEAD", "OPTIONS"} and view_name not in self.read_only_allowed_posts:
            return HttpResponseForbidden("Read-only access is active.")
        if view_name in self.read_only_get_writes:
            return HttpResponseForbidden("Read-only access is active.")
        if view_name == "cellar:request-continue" and request.GET.get("action"):
            return HttpResponseForbidden("Read-only access is active.")
        return None