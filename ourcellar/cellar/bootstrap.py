from django.contrib.auth.models import Group

from cellar.models import Cellar, Rack
from help.models import Function, Menu, MenuItem, Role, RoleFunction, UserRole

DEFAULT_CELLAR_NAME = "My Cellar"
DEFAULT_RACK_NAME = "Default Rack"
DEFAULT_NAVIGATION = (
    ("cellar-list", "Cellars"),
    ("rack-list", "Racks"),
    ("product-list", "Products"),
    ("purchase-list", "Purchases"),
    ("request-list", "Requests"),
    ("rack-inventoryview", "Inventory"),
)
READ_ONLY_FUNCTIONS = (
    "cellar-list",
    "cellar-set",
    "cellaruser-list",
    "rack-list",
    "rack-set",
    "product-list",
    "purchase-list",
    "request-list",
    "request",
    "request-detail",
    "rack-inventoryview",
    "style-list",
    "csr-list",
    "cell-info",
    "request-cart",
)
FULL_ACCESS_FUNCTIONS = tuple(dict.fromkeys((
    *READ_ONLY_FUNCTIONS,
    "cellar-add",
    "cellar-update",
    "cellaruser-add",
    "cellaruser-update",
    "cellaruser-revoke",
    "rack-add",
    "rack-update",
    "rack-delete",
    "rack-configure",
    "rack-productview",
    "request-pick",
    "product-add",
    "product-update",
    "product-copy",
    "product-delete",
    "style-add",
    "style-update",
    "style-delete",
    "csr-add",
    "csr-update",
    "csr-delete",
    "purchase-add",
    "purchse-update",
    "purchase-delete",
    "request-product",
    "request-continue",
    "request-return",
    "request-inventory-pick",
    "cell-toggle",
    "cell-pick",
    "cell-rack",
)))
ADMIN_EXTRACT_FUNCTIONS = (
    "product-export", "product-import", "style-export", "style-import",
    "csr-export", "csr-import", "rack-inventorystocktake",
    "rack-inventoryinsurance", "rack-inventoryused",
)
ADMIN_FUNCTIONS = tuple(dict.fromkeys((*FULL_ACCESS_FUNCTIONS, *ADMIN_EXTRACT_FUNCTIONS)))


def ensure_cellar_roles(user):
    menu, _ = Menu.objects.get_or_create(
        name="OurCellar",
        defaults={"brand": "HA Cellar", "brand_target": "cellar:home"},
    )
    legacy_full_role = Role.objects.filter(
        name="Cellar Admin",
        namespace="cellar",
    ).first()
    full_role = Role.objects.filter(name="Full Access", namespace="cellar").first()
    if full_role is None and legacy_full_role is not None:
        legacy_full_role.name = "Full Access"
        legacy_full_role.menu = menu
        legacy_full_role.save(update_fields=["name", "menu"])
        full_role = legacy_full_role
    elif full_role is None:
        full_role = Role.objects.create(
            name="Full Access",
            namespace="cellar",
            menu=menu,
        )
    elif full_role.menu_id is None:
        full_role.menu = menu
        full_role.save(update_fields=["menu"])

    read_only_role, _ = Role.objects.get_or_create(
        name="Read Only",
        namespace="cellar",
        defaults={"menu": menu},
    )
    if read_only_role.menu_id is None:
        read_only_role.menu = menu
        read_only_role.save(update_fields=["menu"])

    admin_role, _ = Role.objects.get_or_create(
        name="Admin", namespace="cellar", defaults={"menu": menu},
    )
    if admin_role.menu_id is None:
        admin_role.menu = menu
        admin_role.save(update_fields=["menu"])

    function_labels = dict(DEFAULT_NAVIGATION)
    for function_name in ADMIN_FUNCTIONS:
        function = Function.objects.filter(
            namespace="cellar",
            name=function_name,
        ).first()
        legacy_function = Function.objects.filter(
            namespace="cellar",
            name=f"cellar:{function_name}",
        ).first()
        if function is None and legacy_function is not None:
            legacy_function.name = function_name
            legacy_function.save(update_fields=["name"])
            function = legacy_function
        elif function is None:
            label = function_labels.get(function_name, function_name.replace("-", " ").title())
            function = Function.objects.create(
                namespace="cellar",
                name=function_name,
                description=label,
                menu_candidate=function_name in function_labels,
            )

        if function_name in function_labels:
            MenuItem.objects.get_or_create(
                menu=menu,
                function=function,
                name=function_labels[function_name],
                parent=None,
                defaults={"order": list(function_labels).index(function_name)},
            )
        RoleFunction.objects.get_or_create(role=admin_role, function=function)
        if function_name in FULL_ACCESS_FUNCTIONS:
            RoleFunction.objects.get_or_create(role=full_role, function=function)
        if function_name in READ_ONLY_FUNCTIONS:
            RoleFunction.objects.get_or_create(role=read_only_role, function=function)

    RoleFunction.objects.filter(role=read_only_role).exclude(
        function__name__in=READ_ONLY_FUNCTIONS,
    ).delete()
    extract_names = (*ADMIN_EXTRACT_FUNCTIONS, 'stocktake-export', 'insurance-export', 'usage-export', 'region-export')
    RoleFunction.objects.filter(
        role=full_role, function__namespace='cellar',
        function__name__in=(*extract_names, *(f'cellar:{name}' for name in extract_names)),
    ).delete()

    full_user_role, _ = UserRole.objects.get_or_create(
        role=full_role,
        user=user,
        defaults={"active": False},
    )
    read_only_user_role, _ = UserRole.objects.get_or_create(
        role=read_only_role,
        user=user,
        defaults={"active": False},
    )
    if user.is_staff:
        UserRole.objects.get_or_create(role=admin_role, user=user, defaults={"active": False})
    else:
        UserRole.objects.filter(role=admin_role, user=user).delete()
    active_user_role = UserRole.objects.filter(
        user=user,
        role__namespace="cellar",
        active=True,
    ).select_related("role").first()
    if active_user_role is None:
        full_user_role.active = True
        full_user_role.save(update_fields=["active"])
        read_only_user_role.active = False
        read_only_user_role.save(update_fields=["active"])
        return full_role
    return active_user_role.role


def create_default_cellar_and_rack(owner):
    cellar_admin_group, _ = Group.objects.get_or_create(name="Cellar_Admin")
    ensure_cellar_roles(owner)

    cellar = Cellar.objects.filter(owner=owner).order_by("pk").first()
    if cellar is None:
        cellar = Cellar.objects.create(
            name=DEFAULT_CELLAR_NAME,
            owner=owner,
            cellar_group=cellar_admin_group,
        )

    rack = Rack.objects.filter(cellar=cellar, active=True).order_by("pk").first()
    if rack is None:
        rack = Rack.objects.filter(
            name=DEFAULT_RACK_NAME,
            cellar__isnull=True,
        ).first()
        if rack is not None:
            rack.cellar = cellar
            rack.save(update_fields=["cellar"])
        else:
            rack_name = DEFAULT_RACK_NAME
            if Rack.objects.filter(name=rack_name).exists():
                rack_name = f"{DEFAULT_RACK_NAME} {cellar.pk}"
            Rack.objects.create(cellar=cellar, name=rack_name, active=True)