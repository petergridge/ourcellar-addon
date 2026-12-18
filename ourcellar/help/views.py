
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.http import HttpResponseForbidden, HttpResponseNotAllowed
from django.urls import reverse
from django.views.generic.edit import CreateView, UpdateView
from django.views.generic.list import ListView

from help.models import HelpPage, UserRole, RoleFunction, Function, Role
from optimistic_lock import ConcurrentUpdate
import markdown

app_name = 'help'

def custom_permission_denied_view(request, exception=None):
    return redirect(reverse('main:home'))

class PageCreateView(LoginRequiredMixin, UserPassesTestMixin, CreateView):

    def test_func(self):
        return has_access2(app_name, 'help_create', self.request.user)
    
    def get_permission_denied_message(self):
        permission = get_object_or_404(Function,namespace=app_name,name='help_create')
        messages.error(self.request, f'Access is denied to the function: {permission}, contact your administrator')

    def get_success_url(self):
        return reverse(f'{app_name}:help_list')

    model = HelpPage
    fields = ["help_ref","help_text"]
    template_name = f'{app_name}/help_form.html' 

class PageUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):

    def test_func(self):
        return has_access2(app_name, 'help_update', self.request.user)
    
    def get_permission_denied_message(self):
        permission = get_object_or_404(Function,namespace=app_name,name='help_update')
        messages.error(self.request, f'Access is denied to the function: {permission}, contact your administrator')

    def get_success_url(self):
        return reverse(f'{app_name}:help_list')
    
    model = HelpPage
    fields = ["help_ref","help_text","version"]
    template_name = f'{app_name}/help_form.html' 
    
    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ConcurrentUpdate:
            #data has been updated while this record was open for editing:
            #create a message and reload the page with the new data
            messages.error(self.request, "Record has been modified by another user update not applied")
            return redirect(
                self.request.path
            )

class PageListView(LoginRequiredMixin, UserPassesTestMixin, ListView):

    def test_func(self):
        return has_access2(app_name, 'help_list', self.request.user)

    def get_permission_denied_message(self):
        permission = get_object_or_404(Function,namespace=app_name,name='help_list')
        messages.error(self.request, f'Access is denied to the function: {permission}, contact your administrator 1')

    model = HelpPage
    fields = ["help_ref"]
    template_name = f'{app_name}/help_list.html' 

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        initialise_user(self.request)
        return context

@login_required
def markdown_content_view(request,function):
    #'overload' to support using the PK or Name
    if function.isnumeric():
        markdown_content = HelpPage.objects.filter(pk=function).first()
    else:
        namespace = function.split(':')[0]
        page = function.split(':')[1]
        markdown_content = HelpPage.objects.filter(namespace=namespace,help_ref=page).first()
    md = markdown.Markdown(extensions=["extra","toc","codehilite"])
    content = md.convert(source=markdown_content.help_text)
    context = {"help_text": content}

    return render(
        request,
        f'{app_name}/help_view.html',
        context=context
    )

@login_required
def change_role(request,pk):
    print(f'change_role: {request.user} {pk}')
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    ur = get_object_or_404(UserRole, user=request.user, role__pk=pk)
    namespace = ur.role.namespace
    if namespace == 'cellar' and ur.role.name == 'Admin' and not request.user.is_staff:
        return HttpResponseForbidden('Admin access is required.')
    UserRole.objects.filter(user=request.user, role__namespace=namespace).update(active=False)
    ur.active = True
    ur.save(update_fields=['active'])
    return redirect(reverse(f'{namespace}:home'))

def initialise_user(request):
    # User can have multiple roles in a namespace, only one can be the active role
    # this is not the norm but supports testing
    print(f'initialise_user: {request.user}')
    userroles = UserRole.objects.filter(user__username=request.user).all()
    if userroles.count() == 0:
        return redirect(reverse(f'main:home'))

    # Ensure there is one role active for each namespace the user has access to
    usernamespace = UserRole.objects.values('role__namespace').distinct()
    for namespace in usernamespace:
        # Now check if there is a default for this namespace and set
        if not UserRole.objects.filter(user__username=request.user,
                                       role__namespace=namespace.get('role__namespace'),
                                       active=True).first():
           ur = UserRole.objects.filter(user__username=request.user,
                                        role__namespace=namespace.get('role__namespace')).first()
           ur.active = True
           ur.save()

    return True

def has_access( p_function, p_role):
    '''function determines if the function is available for the specifed role'''
    functions = RoleFunction.objects.filter(role=p_role,function=p_function).all()
    if functions.count()>0:
        return True
    '''determines if the function is available for the extended roles'''
    extends = p_role.role.all()
    for extend in extends:
        function = RoleFunction.objects.filter(role=extend.extends,function=p_function).first()
        if function:
            return True
    '''no access'''

    return False

def has_access2( p_namespace, p_function_name, p_user):
    permission = get_object_or_404(Function,namespace=p_namespace,name=p_function_name)
    print(f'has_access2: {p_namespace} {p_function_name} {p_user}')
    userrole = get_object_or_404(UserRole,role__namespace=p_namespace,user=p_user,active=True).role
    print(f'has_access2: {permission} {userrole}')
    '''function determines if the function is available for the specifed role'''
    return has_access( permission, userrole)


def has_access_function( p_namespace, p_function_name: str, p_user):
    '''function determines if the function is available in any role for the user'''
    userroles = UserRole.objects.filter(user__pk=p_user).all()
    function = get_object_or_404(Function,namespace=p_namespace,name=p_function_name)
    for userrole in userroles:
        if has_access(p_function=function,p_role=userrole.role):
            return True
    return False
