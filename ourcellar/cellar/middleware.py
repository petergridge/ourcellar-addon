from django.contrib.auth import login
from django.contrib.auth.models import Group, User
from django.http import HttpResponseForbidden
from django.utils.deprecation import MiddlewareMixin

from cellar.bootstrap import ensure_cellar_roles
from cellar.models import Cellar, CellarUser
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
    }

    def process_request(self, request):
        ingress_prefix = request.headers.get('X-Forwarded-Prefix') or request.headers.get('X-Ingress-Path')
        if ingress_prefix:
            request.META['SCRIPT_NAME'] = ingress_prefix.rstrip('/')

        request.active_cellar_role = None
        remote_addr = request.META.get('REMOTE_ADDR', '')
        ingress_user_id = request.headers.get('X-Remote-User-Id')
        if (
            not request.user.is_authenticated
            and remote_addr in {'172.30.32.2', '::ffff:172.30.32.2'}
            and ingress_user_id
        ):
            ingress_name = request.headers.get('X-Remote-User-Name')
            display_name = request.headers.get('X-Remote-User-Display-Name')
            username = f'ha_{ingress_user_id}'
            user, created = User.objects.get_or_create(username=username)
            if created:
                user.set_unusable_password()
                user.first_name = (display_name or ingress_name or 'Home Assistant User')[:150]
                user.save(update_fields=['password', 'first_name'])
            ensure_cellar_roles(user)
            cellar = Cellar.objects.filter(active=True).order_by('pk').first()
            if cellar is not None:
                cellar_role, _ = Group.objects.get_or_create(name='Cellar_User')
                CellarUser.objects.get_or_create(
                    cellar=cellar,
                    user=user,
                    defaults={'role': cellar_role, 'active': True},
                )
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')

        if request.user.is_authenticated:
            if request.user.is_staff and not UserRole.objects.filter(
                user=request.user, role__namespace="cellar", role__name="Admin",
            ).exists():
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