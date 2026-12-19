from django import template
from django.shortcuts import get_object_or_404
from django.urls import NoReverseMatch, reverse
from django.utils import html
from django.middleware.csrf import get_token
from help.models import Function, MenuItem, Role, UserRole,Menu, RoleFunction
from help.views import has_access, has_access_function
from django.utils.html import format_html
from django.template.loader import render_to_string

register = template.Library()
app_name = 'help'

def is_there_children(parent,p_role):
    '''ensure that we only include children that user has access to'''
    HTML = ''
    children = MenuItem.objects.filter(parent=parent).order_by('order').all()
    for item in children:
        roleobj = get_object_or_404(Role,pk=p_role)
        if roleobj.namespace == 'cellar' and item.function and item.function.name.removeprefix('cellar:').startswith(('cellar-', 'cellaruser-')):
            continue
        if has_access(item.function, roleobj):
            HTML += '<li > <a class="dropdown-item" href="' + item.function.target +'">' + item.name + '</a> </li>'
    return HTML


from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.html import format_html, mark_safe


def nav_item_is_active(route_name, path):
    route_groups = {
        'rack-list': '/rack/',
        'product-list': ('/product/', '/purchase/', '/style/', '/csr/'),
        'purchase-list': '/purchase/',
        'request-list': '/request/',
        'rack-inventoryview': '/inventory/',
    }
    prefixes = route_groups.get(route_name.removeprefix('cellar:'), ())
    if isinstance(prefixes, str):
        prefixes = (prefixes,)
    return any(prefix in path for prefix in prefixes)


@register.inclusion_tag(f'{app_name}/html_tag.html', takes_context=True)
def navbar(context, p_user, p_namespace, p_menu=None):
    '''tag to add a navbar only giving access items if access is allowed to the target url'''
    request = context.get('request')
    current_path = request.path if request else ''
    p_role = None
    active_role = None
    if p_menu:
        menu = get_object_or_404(Menu, pk=p_menu)
    else:
        roleobj = get_object_or_404(UserRole, role__namespace=p_namespace, user=p_user, active=True).role
        menu = roleobj.menu
        p_role = roleobj.pk
        active_role = roleobj

    target = reverse(menu.brand_target)
    
    html_chunks = []
    
    html_chunks.append(format_html(
        '<nav class="navbar navbar-expand-lg app-navbar">'
        '<div class="container-fluid px-0">'
        '<a class="navbar-brand" href="{}">{}</a>'
        '<button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#appNavbar" '
        'aria-controls="appNavbar" aria-expanded="false" aria-label="Toggle navigation">'
        '<span class="navbar-toggler-icon"></span>'
        '</button>'
        '<div class="collapse navbar-collapse" id="appNavbar">'
        '<ul class="navbar-nav app-primary-nav me-auto">',
        target, menu.brand
    ))

    menuitems = MenuItem.objects.filter(menu=menu, parent=None).order_by('order').all()
    read_only_hidden_navigation = {
        'cellar-list',
        'rack-list',
        'product-list',
        'purchase-list',
        'style-list',
        'csr-list',
    }

    for item in menuitems:
        if p_namespace == 'cellar' and item.function and item.function.name.removeprefix('cellar:').startswith(('cellar-', 'cellaruser-')):
            continue
        if p_namespace == 'cellar' and item.function is None and item.name.casefold() == 'extracts':
            continue
        if (
            p_namespace == 'cellar'
            and item.function
            and item.function.name.removeprefix('cellar:') in {'style-list', 'csr-list'}
        ):
            continue
        if (
            p_namespace == 'cellar'
            and active_role
            and active_role.name == 'Read Only'
            and item.function
            and item.function.name in read_only_hidden_navigation
        ):
            continue
        children = is_there_children(item.id, p_role)
        
        if item.function is None:
            if len(children) > 0:
                html_chunks.append(format_html(
                    '<li class="nav-item dropdown">'
                    '<a class="nav-link dropdown-toggle" href="#" id="appMenu{}" role="button" data-bs-toggle="dropdown" aria-expanded="false">{}</a>'
                    '<ul class="dropdown-menu" aria-labelledby="appMenu{}">{}</ul>'
                    '</li>',
                    item.pk,
                    item.name,
                    item.pk,
                    mark_safe(children)
                ))
        elif has_access(item.function, p_role):
            route_name = item.function.name
            if ':' not in route_name:
                route_name = f'{p_namespace}:{route_name}'
            item_target = reverse(route_name)
            label = 'Pick lists' if route_name == 'cellar:request-list' and item.name == 'Requests' else item.name
            active = nav_item_is_active(route_name, current_path)
            html_chunks.append(format_html(
                '<li class="nav-item">'
                '<a class="nav-link{}" href="{}"{}>{}</a>'
                '</li>',
                ' active' if active else '',
                item_target,
                mark_safe(' aria-current="page"') if active else '',
                label,
            ))

    if (
        p_user
        and p_user.is_staff
        and p_namespace == 'cellar'
        and active_role
        and active_role.name == 'Admin'
    ):
        html_chunks.append(mark_safe(render_to_string('cellar/navbar_extracts.html', {'active_cellar_role': active_role, 'is_admin_staff': True})))
        html_chunks.append(format_html(
            '<li class="nav-item"><a class="nav-link" href="{}">Admin</a></li>',
            reverse('admin:index'),
        ))

    if p_user:
        userroles = UserRole.objects.filter(user=p_user, role__menu=menu)
        if p_namespace == 'cellar':
            role_names = ('Read Only', 'Full Access', 'Admin') if p_user.is_staff else ('Read Only', 'Full Access')
            userroles = userroles.filter(role__name__in=role_names)
        userroles = userroles.all()
        if len(userroles) > 1:
            html_chunks.append(format_html(
                '<li class="nav-item dropdown">'
                '<a class="nav-link dropdown-toggle" href="#" id="appAccessDropdown" role="button" data-bs-toggle="dropdown" aria-expanded="false">Access: {}</a>'
                '<ul class="dropdown-menu" aria-labelledby="appAccessDropdown">',
                active_role.name if active_role else "Access"
            ))

            for role in userroles:
                # FIXED: Force the primary key into a precise single-item tuple (pk,)
                role_target = reverse('help:change_role', args=(role.role.pk,))
                
                if str(role.role.pk) == str(p_role):
                    html_chunks.append(format_html(
                        '<li><a class="dropdown-item" href="{}"><b>{}</b></a></li>',
                        role_target, role.role.name
                    ))
                else:
                    html_chunks.append(format_html(
                        '<li><a class="dropdown-item" href="{}">{}</a></li>',
                        role_target, role.role.name
                    ))
                    
            html_chunks.append(mark_safe('</ul></li>'))

    if p_user and p_user.is_authenticated:
        csrf_token = get_token(request) if request else ''
        html_chunks.append(format_html(
            '<li class="nav-item dropdown ms-lg-auto app-account-menu">'
            '<a class="nav-link dropdown-toggle" href="#" id="appAccountDropdown" role="button" '
            'data-bs-toggle="dropdown" aria-expanded="false"><i class="bi bi-person-circle me-1" aria-hidden="true"></i>{}</a>'
            '<ul class="dropdown-menu dropdown-menu-end" aria-labelledby="appAccountDropdown">'
            '<li><a class="dropdown-item" href="{}"><i class="bi bi-key me-2" aria-hidden="true"></i>Change password</a></li>'
            '<li><form method="post" action="{}"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="dropdown-item"><i class="bi bi-box-arrow-right me-2" aria-hidden="true"></i>Sign out</button></form></li>'
            '</ul></li>',
            p_user.get_username(),
            reverse('password_change'),
            reverse('logout'),
            csrf_token,
        ))

    html_chunks.append(mark_safe('</ul></div></div></nav>'))

    final_html = mark_safe(''.join(html_chunks))

    return {'html_tag': final_html}
         

    # Closing tags
    html_chunks.append(mark_safe('</ul></div></div></nav>'))

    # 2. Join all chunks cleanly together. Since they are SafeString objects, 
    # using mark_safe on the final joined string is safe.
    final_html = mark_safe(''.join(html_chunks))

    return {'html_tag': final_html}



@register.inclusion_tag(f'{app_name}/html_tag.html', takes_context=True)
def a_tag(context, namespace, function, key, text, p_class=''):
    '''tag to add a link only if access is allowed to the target url'''
    func = get_object_or_404(Function, name=function, namespace=namespace)
    request = context.get('request')
    if request is None:
        return {'html_tag': format_html('<a>{}</a>', text)}
    user_role = UserRole.objects.filter(
        user=request.user,
        role__namespace=namespace,
        active=True,
    ).select_related('role').first()
    if user_role is None:
        return {'html_tag': format_html('<a>{}</a>', text)}
    role = user_role.role

    if has_access(func, role):
        target = reverse(f'{namespace}:{function}', args=[key])
        # Pass variables as arguments to safely escape class, href, and text
        html_tag = format_html('<a class="{}" href="{}">{}</a>', p_class, target, text)
    else:
        try:
            target = reverse(func.alt_target, args=[key])
            html_tag = format_html('<a class="{}" href="{}">{}</a>', p_class, target, text)
        except Exception: # Avoid bare except clauses
            html_tag = format_html('<a>{}</a>', text)

    return {'html_tag': html_tag}


@register.inclusion_tag(f'{app_name}/html_tag.html')
def help_tag(namespace,function):

  '''Tag to add the ? icon with link to relevant help text'''
  target = reverse('help:help_show', args=[f'{namespace}:{function}'])

  HTML = \
  '<a class="icon-link p-2" href="' + target + '">' \
     + '<i class="bi-question-circle"></i>' \
     + '</a>'

  return {'html_tag':html.format_html(HTML)}


@register.inclusion_tag(f'{app_name}/html_tag.html', takes_context=True)
def a_button_tag(context, namespace, functionx, text=None, key=None, p_class=None):
    '''tag to add a button only if access is allowed to the target url via the current role'''
    print(f'namespace: {namespace}, function: {functionx}, text: {text}, key: {key}, p_class: {p_class}')
    # 1. Fetch function securely (avoid bare except blocks)
    try:
        permission_name = {
            'rack-configure2': 'rack-configure',
        }.get(functionx, functionx)
        func = get_object_or_404(Function, name=permission_name, namespace=namespace)
    except Exception as e:
        print(f"Function not found: {functionx} in namespace: {namespace}. Error: {e}")
        return {'html_tag': ''} # Return empty dict to prevent template rendering crashes

    request = context.get('request')
    if request is None:
        return {'html_tag': ''}
    user_role = UserRole.objects.filter(
        user=request.user,
        role__namespace=namespace,
        active=True,
    ).select_related('role').first()
    if user_role is None or not has_access(func, user_role.role):
        return {'html_tag': ''}

    # 3. Resolve the URL securely with error tracking
    # If namespace is missing or evaluated as None/empty string, drop the colon
    url_name = f'{namespace}:{functionx}' if namespace else functionx
    
    try:
        if key:
            target = reverse(url_name, args=(key,))
        else:
            target = reverse(url_name)
    except NoReverseMatch:
        print(f"URL Route matching '{url_name}' was not found in your urls.py configs.")
        return {'html_tag': format_html('<a>{}</a>', text)}

    # 4. Fallback default class styling
    button_class = p_class if p_class else "btn btn-outline-primary btn-sm"

    # 5. Output safe HTML structure
    return {
        'html_tag': format_html('<a class="{}" href="{}">{}</a>', button_class, target, text)
    }

  

@register.inclusion_tag(f'{app_name}/html_tag.html')
def a_button2_tag(namespace, function, text, user, key=None, p_class=None):
  '''tag to add a button only if access is allowed to the target url in any role'''
  try:
    func = get_object_or_404(Function,name=function,namespace=namespace)
  except:
    return
  
  if has_access_function(namespace, func.name, user):
    if key:
      target = reverse(f'{namespace}:{function}', args=[key])
    else:
      target = reverse(f'{namespace}:{function}')
    if p_class:
      HTML = '<a class="'+ p_class +'" href="' + target + '" >' + text + '</a>'
    else:
      HTML = '<a class="btn btn-outline-primary btn-sm" href="' + target + '" >' + text + '</a>'
    return {'html_tag':html.format_html(HTML)}


@register.inclusion_tag(f'{app_name}/html_tag.html', takes_context=True)
def archive_button(context, namespace, function, key, text="Archive", p_class=""):
    request = context.get("request")
    if request is None:
        return {"html_tag": ""}
    user_role = UserRole.objects.filter(
        user=request.user,
        role__namespace=namespace,
        active=True,
    ).select_related("role").first()
    if user_role is None:
        return {"html_tag": ""}

    permission = Function.objects.filter(namespace=namespace, name=function).first()
    if permission is None or not has_access(permission, user_role.role):
        return {"html_tag": ""}

    target = reverse(f"{namespace}:{function}", args=(key,))
    csrf_token = get_token(request)
    button_class = p_class or "btn btn-outline-danger btn-sm"
    return {
        "html_tag": format_html(
            '<form method="post" action="{}">'
            '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="{}" onclick="return confirm(\'Archive this item?\')">{}</button>'
            '</form>',
            target,
            csrf_token,
            button_class,
            text,
        )
    }
  
