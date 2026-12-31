
# Create your views here.
import django_tables2
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin,UserPassesTestMixin
from django.contrib.auth.models import User, Group
from django.db import transaction
from django.db.models import Count, Q, Max, F, Sum, Prefetch, Exists, OuterRef
from django.http import Http404, HttpResponse,HttpResponseRedirect,HttpResponseBadRequest, HttpResponseForbidden, FileResponse, JsonResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.dateparse import parse_date
from django.views.generic import ListView,View,TemplateView
from django.views.generic.edit import CreateView, DeleteView, UpdateView
from django.views.decorators.http import require_http_methods, require_POST
from django.urls import reverse_lazy, reverse
# from django.template import loader
# from django.apps import AppConfig

from copy import copy
import uuid
import csv
import json

from help.views import has_access2

import cellar.models as models
import cellar.filters as filters
import cellar.tables as tables
import cellar.forms as forms
from cellar.wine_research import RESEARCH_FIELDS, WineResearchError, find_wine_details, valid_bottle_volume
from cellar.vision import (
    MAX_IMAGE_BYTES,
    SUPPORTED_IMAGE_TYPES,
    VisionAPIError,
    VisionConfigurationError,
    extract_product_from_image,
)
from cellar.wled import PICK_LIGHT_COLORS, WLEDError, sync_pick_lights
from cellar.inventory_service import (
    InventoryTransitionError,
    reserve_bottle,
    supply_bottle,
    return_supplied_bottle,
)

app_name = 'cellar'

# class MyAppConfig(AppConfig):
#     name = 'cellar'

#     #if os.environ.get('RUN_MAIN'):
#     ca = Group.objects.update_or_create(name='Cellar_Owner')
#     ca = Group.objects.update_or_create(name='Cellar_Admin')
#     cu = Group.objects.update_or_create(name='Cellar_User')
#     cg = Group.objects.update_or_create(name='Cellar_Guest')
#     admin = Group.objects.update_or_create(name='Admin')

#     try:
#         obj = User.objects.get(username='admin')
#     except User.DoesNotExist:
#         u = User(username='admin')
#         u.password = 'changeme'
#         u.save()
#         cgadmin = Group.objects.get(name='Admin')
#         u.groups.add(admin)

@login_required(login_url='/')
def anonymous_or_real(request):
    request.session['request_enabled'] = True

    if request.user.is_authenticated:

        #write debug info to the terminal
        #print(f'User: {request.user.username}')
        
        #set defaults
        cellarlist=[]
        cellars = models.CellarUser.objects.filter(user=request.user)
        for r in cellars:
            cellarlist.append({'pk':r.cellar.pk,'name':r.cellar.name})
        request.session['cellars'] = cellarlist

        if request.session.get('cellar',None) == None and len(cellars) > 0:
            request.session['cellar'] = cellarlist[0].get('pk')
            request.session['cellar_name'] = cellarlist[0].get('name')
        # no cellar yet?
        if request.session.get('cellar',None):
            cellar = get_object_or_404(models.Cellar, pk=request.session['cellar'])
            request.session['owner'] = cellar.owner.username

            racklist = []
            racks = models.Rack.objects.filter(cellar__pk=request.session['cellar'], active=True)
            for r in racks:
                racklist.append({'pk':r.pk,'name':r.name})
            request.session['racks'] = racklist        
            if request.session.get('rack',None) == None and len(racks) > 0:
                request.session['rack'] = racks[0].id
                request.session['rack_name'] = racks[0].name


class CellarSet(LoginRequiredMixin,UserPassesTestMixin,View):
    '''Set the current active Cellar'''
    def test_func(self):
        security = 'cellar-set'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


    def get(self, request, *args, **kwargs):
        pk = self.kwargs.get('pk')
        cellar = get_object_or_404(models.Cellar, pk=pk)
        # if cellar.pk != self.request.session['cellar']:
        #cellar changed clear the cart
        if self.request.session.get('cart',None): del self.request.session['cart']
        self.request.session['cellar'] = cellar.pk
        self.request.session['cellar_name'] = cellar.name
        self.request.session['rack'] = None
        self.request.session['rack_name'] = None

        #refreash the current page
        return HttpResponseRedirect(reverse_lazy('cellar:cellar-list'))
        #return redirect('/')

class RackSet(LoginRequiredMixin,UserPassesTestMixin,View):
    '''Set the current active Rack'''
    def test_func(self):
        # return True
        security = 'rack-set'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get(self, request, *args, **kwargs):
        
        pk = self.kwargs.get('pk')
        rack = get_object_or_404(models.Rack, pk=pk)
        request.session['rack'] = rack.pk

        request.session['rack_name'] = rack.name
        destination = request.GET.get('next') or request.META.get('HTTP_REFERER')
        if destination and url_has_allowed_host_and_scheme(
            destination, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
        ):
            return redirect(destination)
        return redirect('cellar:home')

class CellarCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    '''Create a new Cellar'''
    login_url = '/'
    model = models.Cellar
    form_class= forms.Cellar_Form
    success_url = reverse_lazy("cellar:rack-add")
    def test_func(self):
        # return True
        security ='cellar-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


    def form_valid(self, form):
        # Additional processing can be done here if needed
        instance = form.instance

        cleaned_data = form.cleaned_data
        uid = str(uuid.uuid4().int)
        #create cellar group
        cg = Group(name=cleaned_data['name']+'_'+uid)
        cg.save()
        pk = str(cg.pk)
        cg.name = cleaned_data['name']+'_'+pk
        cg.save()
    
        #add cellar group to cellar owner
        owner = cleaned_data['owner']
        owner.groups.add(cg)
        instance.cellar_group = cg

        new_cellar = form.save()

        #make active cellar
        if self.request.session.get('cart',None): del self.request.session['cart']
        self.request.session['cellar'] = new_cellar.pk
        self.request.session['cellar_name'] = new_cellar.name
        self.request.session['rack'] = None
        self.request.session['rack_name'] = None     
        return super().form_valid(form)

class CellarUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    '''Update an existing Cellar'''
    login_url = '/'
    model = models.Cellar
    form_class= forms.Cellar_Update_Form
    success_url = reverse_lazy("cellar:cellar-list")
    def test_func(self):
        # return True
        security = 'cellar-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


class CellarListView(LoginRequiredMixin,UserPassesTestMixin, django_tables2.SingleTableView):
    '''List Cellars'''
    login_url = '/'
    model = models.Cellar
    table_class = tables.CellarTable
    def test_func(self):
        # return True
        security = 'cellar-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)



class CellarUserListView(LoginRequiredMixin,UserPassesTestMixin, django_tables2.SingleTableView):
    login_url = '/'
    table_class = tables.CellarUserTable
    def test_func(self):
        # return True
        security = 'cellaruser-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_queryset(self):
        queryset = models.CellarUser.objects.filter(cellar__id=self.request.session['cellar'])
        return queryset

@login_required(login_url='/')
def find_users_and_send_email(pk):
    from django.http import HttpRequest
    from django.contrib.auth.forms import PasswordResetForm
    from django.contrib.auth.models import User
    import logging
    logger = logging.getLogger(__name__)
    
    users = User.objects.filter(pk=pk)
    for user in users:
        try:
            if user.email:
                logger.info("Sending email for to this email:", user.email)
                form = PasswordResetForm({'email': user.email})
                
                assert form.is_valid()
                request = HttpRequest()
                request.META['SERVER_NAME'] = '127.0.0.1'
                request.META['SERVER_PORT'] = '443'
                form.save(
                    request= request,
                    use_https=True,
                    from_email="webmaster@localhost", 
                    email_template_name='registration/new_user_password_reset_email.html')

        except Exception as e:
            continue

    return 'done'

class CellarUserAdd(LoginRequiredMixin,UserPassesTestMixin,TemplateView):
    login_url = '/'
    template_name = 'cellar/cellaruser_form.html'    
    success_url = reverse_lazy('cellar:cellaruser-list')
    def test_func(self):
        # return True
        security = 'cellaruser-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = forms.UserForm()
        context =  {"form": form}
        return context
    
    def post(self, request, *args, **kwargs):
        context = self.get_context_data(**kwargs)
        # create a form instance and populate it with data from the request:
        form = forms.UserForm(request.POST)
        # check whether it's valid:
        if form.is_valid():
            #User.objects.create_user(username=form.username,email=form.email_address,password=form.password)
            count = User.objects.filter(email=form.cleaned_data["email"]).count()
            if count == 1:
                u = User.objects.filter(username=form.cleaned_data["email"])[0]
                #insert into cellarusers if it isn't already
            elif User.objects.filter(email=form.fields['email']).count() > 1:
                print(f'dang email is not unique %s' % count)
            else:
                u = User(username=form.cleaned_data['email'], 
                         email=form.cleaned_data['email'], 
                         first_name=form.cleaned_data['firstname'], 
                         last_name=form.cleaned_data['lastname'])
                u.password = str(uuid.uuid4().int)
                u.save()
                find_users_and_send_email(u.pk)

            from cellar.bootstrap import ensure_cellar_roles
            ensure_cellar_roles(u)
            role= get_object_or_404(Group, name=form.cleaned_data['role'])
            cu = models.CellarUser(user=u,cellar_id=request.session['cellar'],role=role)
            cu.save()
            # redirect to a new URL:
            return HttpResponseRedirect(reverse('cellar:cellaruser-list'))

class CellarUserUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    model = models.CellarUser
    form_class= forms.CellarUser_Update_Form
    success_url = reverse_lazy("cellar:cellaruser-list")
    def test_func(self):
        # return True
        security = 'cellaruser-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

        kwargs = super(CellarUserUpdateView, self).get_form_kwargs(*args, **kwargs)
        kwargs['request'] = self.request
        return kwargs

    def form_valid(self, form):
        self.object = form.save()
        anonymous_or_real(self.request)
        return HttpResponseRedirect(self.get_success_url())

class CellarUserRevokeView(LoginRequiredMixin,UserPassesTestMixin,DeleteView):
    login_url = '/'
    model = models.CellarUser
    success_url = reverse_lazy("cellar:cellaruser-list")
    def test_func(self):
        # return True
        security ='cellaruser-revoke'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

class RackListView(LoginRequiredMixin,UserPassesTestMixin,django_tables2.SingleTableView):
    #login_url = '/'

    table_class = tables.RackTable
    def test_func(self):
        # return True
        security = 'rack-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_queryset(self):
        queryset = models.Rack.objects.filter(active=True).annotate(
            bottle_capacity=Sum('location__capacity', filter=Q(location__active=True), default=0),
        )
        cellar_id = self.request.session.get('cellar')
        if cellar_id is None:
            return queryset.filter(cellar__isnull=True)
        return queryset.filter(Q(cellar_id=cellar_id) | Q(cellar__isnull=True))

class RackCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    login_url = '/'
    model = models.Rack
    form_class= forms.Rack_Form
    success_url = reverse_lazy("cellar:rack-configure")
    def test_func(self):
        # return True
        security = 'rack-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_initial(self):
        cellar_id = self.request.session.get('cellar')
        if cellar_id is None:
            return {}
        cellar = models.Cellar.objects.filter(pk=cellar_id).first()
        return {'cellar': cellar} if cellar else {}

    def form_valid(self, form):
        self.object = form.save(commit=False)
        if self.object.cellar_id is None and self.request.session.get('cellar'):
            self.object.cellar_id = self.request.session['cellar']
        self.object.save()
        self.request.session['rack'] = self.object.id
        self.request.session['rack_name'] = form.cleaned_data['name']
        if self.object.cellar_id is not None:
            self.request.session['cellar'] = self.object.cellar_id
        return HttpResponseRedirect(self.get_success_url())

class RackUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    model = models.Rack
    form_class= forms.Rack_Form
    success_url = reverse_lazy("cellar:rack-configure")
    def test_func(self):
        # return True
        security = 'rack-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

class RackDeleteView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.Rack

# Mark rack as 'deleted'
# remove any outstanding requests
# unrack any racked products
# hide rack from any active menus
# include rack in reporting
    def test_func(self):
        # return True
        security = 'rack-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def post(self, request, *args, **kwargs):   
        #mark rack as inactive
        pk = self.kwargs.get('pk')
        rack = get_object_or_404(models.Rack, pk=pk)
        rack.active = False
        rack.save()
        #mark all unused bottles as unracked
        qs = models.Inventory.objects \
                        .filter(location_inv__location__rack__pk=pk,status__in = ('R')) \
                        .all()
        #update reserved records make unracked
        for inv in qs:
            newinv = copy(inv)
            newinv.request = None
            newinv.last_actioned_by = None
            newinv.pk = None
            inv.status = 'D' #rejected
            inv.last_actioned_by = request.user
            newinv.status = 'U'
            inv.save()
            newinv.save()
        #update instock records to Unracked
        qs = models.Inventory.objects \
                         .filter(location_inv__location__rack__pk=pk,status__in = ('I')) \
                         .update(status='U')
        qs = models.Location.objects \
                        .filter(rack__pk=pk,inventory__status__in = ('U')) \
                        .update(inventory=None)
        models.Location.objects \
                .filter(rack__pk=pk,inventory2__status__in = ('U')) \
                .update(inventory2=None)
        qs = models.InventoryLocation.objects \
                        .filter(location__rack__pk=pk,inventory__status__in = ('U')) \
                        .update(inventory=None)

        return HttpResponseRedirect(reverse_lazy('cellar:rack-list'))

@login_required(login_url='/')
@require_http_methods(['GET', 'POST'])
def RackWLEDConfigureView(request, pk):
    role = getattr(request, 'active_cellar_role', None)
    if not role or not (role.name == 'Full Access' or (role.name == 'Admin' and request.user.is_staff)):
        return HttpResponseForbidden('Full access is required.')
    rack = get_object_or_404(
        models.Rack.objects.filter(
            Q(cellar__owner=request.user) | Q(cellar__cellaruser_cellar__user=request.user, cellar__cellaruser_cellar__active=True),
            cellar_id=request.session.get('cellar'),
            active=True,
        ).distinct(),
        pk=pk,
    )
    configuration = models.RackWLEDSettings.objects.filter(rack=rack).first()
    form = forms.RackWLEDSettingsForm(request.POST or None, instance=configuration)
    if request.method == 'POST' and form.is_valid():
        settings_record = form.save(commit=False)
        settings_record.rack = rack
        settings_record.save()
        action = request.POST.get('action', 'save')
        if action in ('test', 'off'):
            try:
                if action == 'test':
                    sync_pick_lights(settings_record, row=1, column=1)
                else:
                    sync_pick_lights(settings_record)
            except WLEDError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, 'Test cell illuminated.' if action == 'test' else 'Rack lights turned off.')
            return redirect('cellar:rack-wled-configure', pk=rack.pk)
        messages.success(request, 'WLED settings saved.')
        return redirect('cellar:rack-configure2', pk=rack.pk)
    return render(request, 'cellar/rack_wled_form.html', {'form': form, 'rack': rack})


@login_required(login_url='/')
@require_POST
def RackWLEDSyncView(request, pk):
    role = getattr(request, 'active_cellar_role', None)
    if not role or not (role.name == 'Full Access' or (role.name == 'Admin' and request.user.is_staff)):
        return HttpResponseForbidden('Full access is required.')
    rack = get_object_or_404(
        models.Rack.objects.filter(
            Q(cellar__owner=request.user) | Q(cellar__cellaruser_cellar__user=request.user, cellar__cellaruser_cellar__active=True),
            cellar_id=request.session.get('cellar'),
            active=True,
        ).distinct(),
        pk=pk,
    )
    settings_record = get_object_or_404(models.RackWLEDSettings, rack=rack, enabled=True)
    request_id = request.POST.get('request_id', '')
    if not request_id.isascii() or not request_id.isdigit() or len(request_id) > 18:
        return HttpResponseBadRequest('Invalid pick list.')
    pick_list = get_object_or_404(models.Request, pk=request_id, cellar=rack.cellar)
    locations = []
    total_locations = 0
    if request.POST.get('clear') != '1':
        pending_locations = models.Location.objects.filter(rack=rack, active=True).filter(
            Q(inventory__status=models.Inventory.RESERVED, inventory__request=pick_list)
            | Q(inventory2__status=models.Inventory.RESERVED, inventory2__request=pick_list),
        ).order_by('-row', 'column', 'pk')
        total_locations = pending_locations.count()
        locations = list(pending_locations[:len(PICK_LIGHT_COLORS)])
    cell_coordinates = [(location.row, location.column) for location in locations]
    try:
        if cell_coordinates:
            sync_pick_lights(settings_record, cells=cell_coordinates)
        else:
            sync_pick_lights(settings_record)
    except WLEDError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=502)
    return JsonResponse({
        'status': 'OK',
        'row': locations[0].row if locations else None,
        'column': locations[0].column if locations else None,
        'cells': [
            {
                'row': location.row,
                'column': location.column,
                'color': PICK_LIGHT_COLORS[index]['hex'],
                'color_name': PICK_LIGHT_COLORS[index]['name'],
            }
            for index, location in enumerate(locations)
        ],
        'total': total_locations,
    })


@login_required(login_url='/')
@require_POST
def RackWLEDHighlightView(request):
    role = getattr(request, 'active_cellar_role', None)
    if not role or not (role.name == 'Full Access' or (role.name == 'Admin' and request.user.is_staff)):
        return HttpResponseForbidden('Full access is required.')
    cellar_id = request.session.get('cellar')
    if not cellar_id:
        raise Http404('No active cellar.')
    if not request.user.is_staff and not models.CellarUser.objects.filter(
        cellar_id=cellar_id, user=request.user, active=True,
    ).exists():
        return HttpResponseForbidden('Access denied.')
    location = get_object_or_404(
        models.Location.objects.select_related('rack'),
        pk=request.POST.get('cell_id'),
        rack__cellar_id=cellar_id,
        rack__active=True,
        active=True,
    )
    settings_record = get_object_or_404(models.RackWLEDSettings, rack=location.rack, enabled=True)
    try:
        sync_pick_lights(settings_record, row=location.row, column=location.column)
    except WLEDError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=502)
    return JsonResponse({'status': 'OK', 'row': location.row, 'column': location.column})


class RackConfigure(LoginRequiredMixin,UserPassesTestMixin,TemplateView):
    login_url = '/'
    template_name = 'cellar/rack_configure.html'    
    def test_func(self):
        # return True
        security = 'rack-configure'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rack_pk = self.kwargs.get('pk',self.request.session['rack'])
        self.request.session['rack'] = rack_pk
        qs = models.Location.objects.filter(rack=rack_pk)
        rows =qs.aggregate(Max('row'))['row__max']
        columns = qs.aggregate(Max('column'))['column__max']
        rack = get_object_or_404(models.Rack, pk=rack_pk)       
        cells = models.Location.objects.filter(rack=rack).order_by('-row','column').all()
        badgereserved = models.Location.objects.filter(Q(inventory__status='R') | Q(inventory2__status='R')).count()
        badgeunracked = models.Inventory.objects.values('product').filter(status = 'U').distinct().count()
        click_mode = self.request.POST.get('click_mode', '2')
        if click_mode not in ('1', '2', 'disable'):
            click_mode = '2'
        new_capacity = self.request.POST.get('new_capacity', '2')
        if new_capacity not in ('1', '2', 'disable'):
            new_capacity = '2'
        context = {'cells':cells,'rack_pk':rack_pk,'rows':rows, 'columnsrange':range(columns),'badgereserved':badgereserved,'badgeunracked':badgeunracked,
               'can_remove_row': qs.exclude(row=rows).exists(),
                   'can_remove_column': qs.exclude(column=columns).exists(),
                   'new_capacity': new_capacity,
                   'click_mode': click_mode}
        return context

    def post(self, request, *args, **kwargs):
        rack_pk = self.kwargs.get('pk',self.request.session['rack'])
        self.request.session['rack'] = rack_pk
        context = self.get_context_data(**kwargs)
        qs = models.Location.objects.filter(rack=rack_pk)
        rows =qs.aggregate(Max('row'))['row__max']
        columns = qs.aggregate(Max('column'))['column__max']
        rack = get_object_or_404(models.Rack, pk=rack_pk)       
        cells = models.Location.objects.filter(rack=rack).order_by('-row','column').all()

        action = request.POST.get('action')
        pk = request.POST.get('cellid')
        rack = get_object_or_404(models.Rack, pk=rack_pk)       

        if action in ('ar', 'ac', 'acl'):
            new_capacity = request.POST.get('new_capacity', '2')
            if new_capacity not in ('1', '2', 'disable'):
                return HttpResponseBadRequest('Invalid cell capacity')
            capacity = int(new_capacity) if new_capacity != 'disable' else 2
            cell_active = new_capacity != 'disable'

        if action in ('update_cell', 'unrack_cell'):
            capacity = request.POST.get('cell_capacity')
            if capacity not in ('1', '2'):
                return HttpResponseBadRequest('Invalid cell capacity')
            loc = get_object_or_404(qs, pk=pk)
            target_active = request.POST.get('cell_active') == 'on'
            conflicts = []
            if capacity == '1' and loc.inventory2_id:
                conflicts.append(loc.inventory2)
            if not target_active:
                conflicts.extend(item for item in (loc.inventory, loc.inventory2) if item)
            conflicts = list({item.pk: item for item in conflicts}.values())

            if conflicts and action == 'update_cell':
                if not target_active:
                    messages.error(request, 'Cannot disable this cell while it contains a bottle. Unrack the bottle first, or cancel.')
                else:
                    messages.error(request, 'Cannot set one-bottle capacity while position 2 is occupied. Unrack that bottle first, or cancel.')
            elif conflicts and any(item.status != models.Inventory.INSTOCK for item in conflicts):
                messages.error(request, 'This cell contains a reserved or supplied bottle. Remove it from the pick list before changing the cell.')
            else:
                with transaction.atomic():
                    for inventory in conflicts:
                        inventory.status = models.Inventory.UNRACKED
                        inventory.save(update_fields=['status'])
                        models.InventoryLocation.objects.filter(inventory=inventory).delete()
                    if not target_active or capacity == '1':
                        if loc.inventory in conflicts:
                            loc.inventory = None
                    if not target_active or capacity == '1':
                        if loc.inventory2 in conflicts:
                            loc.inventory2 = None
                    loc.capacity = int(capacity)
                    loc.active = target_active
                    loc.save(update_fields=['inventory', 'inventory2', 'capacity', 'active'])
                if action == 'unrack_cell' and conflicts:
                    messages.success(request, 'Bottle(s) unracked and the cell was updated.')

        if action == 'toggle':
            loc = get_object_or_404(models.Location, pk=pk)
            loc.active = not loc.active
            loc.save()
        
        if action == 'ar':
            for x in range (1,columns+1):
                l = models.Location(active=cell_active,row=rows+1,column=x,rack=rack,capacity=capacity)
                l.save()
        
        if action in ('ac', 'acl'):
            with transaction.atomic():
                if action == 'acl':
                    qs.update(column=F('column') + 1)
                new_column = 1 if action == 'acl' else columns + 1
                for x in range (1,rows+1):
                    l = models.Location(active=cell_active,row=x,column=new_column,rack=rack,capacity=capacity)
                    l.save()

        if action == 'dr' and qs.exclude(row=rows).exists():
            models.Location.objects \
                    .filter(rack=rack,row=rows).delete()

        if action == 'dc' and qs.exclude(column=columns).exists():
            models.Location.objects \
                    .filter(rack=rack,column=columns).delete()
        return self.render_to_response(self.get_context_data(**kwargs))

class RackProduct(LoginRequiredMixin,UserPassesTestMixin,TemplateView):
    login_url = '/'
    template_name = 'cellar/rack_productview.html'    

    def test_func(self):
        # return True
        security = 'rack-productview'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        product_pk = self.kwargs.get('product_pk')
        rack_pk = self.request.session['rack']
        qs = models.Location.objects.filter(rack=rack_pk)
        rows =qs.aggregate(Max('row'))['row__max']
        columns = qs.aggregate(Max('column'))['column__max']
        unracked=0
        qs = models.Inventory.objects \
                            .filter(cellar__id=self.request.session['cellar'], product__pk=product_pk,status__in = ('U')) 
        unracked = len(qs)
        cells = models.Location.objects.filter(rack_id=rack_pk).order_by('-row','column')      
        badgereserved = 0
        qs = models.Location.objects.filter(Q(inventory__status='R') | Q(inventory2__status='R'))
        badgereserved = len(qs)
        badgeunracked = 0
        qs = models.Inventory.objects.values('product').filter(status = 'U').distinct()
        badgeunracked = len(qs)

        if product_pk:
            product = get_object_or_404(models.Product,pk = product_pk)
            context = {'cells':cells,'rows':rows, 'columnsrange':range(columns), 'product':product, 'unracked':unracked,'badgereserved':badgereserved,'badgeunracked':badgeunracked}
#        else:
#            context = {'cells':cells,'rows':rows, 'columnsrange':range(columns), 'product':None, 'unracked':0,'badgereserved':badgereserved,'badgeunracked':badgeunracked}
        
        return context

class RackPick(LoginRequiredMixin,UserPassesTestMixin,TemplateView):
    login_url = '/'
    template_name = 'cellar/rack_pickview.html'    

    def test_func(self):
        # return True
        security = 'request-pick'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get(self, request, *args, **kwargs):
        explicit_request_id = kwargs.get('request_pk')
        cellar_id = request.session.get('cellar')
        active_request = models.Request.objects.filter(
            cellar_id=cellar_id,
            active=True,
            inventory_request__status=models.Inventory.RESERVED,
        ).distinct().order_by('pk').first()
        if explicit_request_id:
            request_record = models.Request.objects.filter(
                pk=explicit_request_id,
                cellar_id=cellar_id,
            ).first()
            is_stale = request_record is None or not request_record.inventory_request.filter(
                status=models.Inventory.RESERVED,
            ).exists()
            if is_stale:
                messages.info(request, 'That pick list has already been completed or updated on another device.')
                if active_request is not None and (
                    request_record is None or active_request.pk != request_record.pk
                ):
                    return redirect('cellar:request-pick')
                return redirect('cellar:request-list')
        elif active_request is None:
            messages.info(request, 'There are no reserved bottles waiting on a pick list.')
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        #initialise the form
        context = super().get_context_data(**kwargs)
        cellar_id = self.request.session.get('cellar')
        request_pk = self.kwargs.get('request_pk')
        if request_pk:
            request_pk = int(request_pk)
        rack_pk = self.request.session['rack']
        active_request = None
        if request_pk:
            active_request = get_object_or_404(
                models.Request,
                pk=request_pk,
                cellar_id=cellar_id,
            )
        else:
            active_request = models.Request.objects.filter(
                cellar_id=cellar_id,
                active=True,
                inventory_request__status=models.Inventory.RESERVED,
            ).distinct().order_by('pk').first()
            if active_request is not None:
                request_pk = active_request.pk

        if active_request is not None:
            pick_racks = models.Rack.objects.filter(
                active=True,
                pk__in=models.RequestInventory.objects.filter(
                    request_id=active_request.pk,
                    inventory__status=models.Inventory.RESERVED,
                ).values('location__rack_id'),
            )
            requested_rack = self.request.GET.get('rack')
            if requested_rack:
                if not requested_rack.isdecimal():
                    raise Http404('Rack not found')
                rack = get_object_or_404(pick_racks, pk=requested_rack)
            else:
                rack = pick_racks.filter(pk=rack_pk).first() or pick_racks.order_by('pk').first()
            if rack is not None:
                rack_pk = rack.pk
                self.request.session['rack'] = rack_pk
                self.request.session['rack_name'] = rack.name
        qs = models.Location.objects.filter(rack=rack_pk)
        rows =qs.aggregate(Max('row'))['row__max']
        columns = qs.aggregate(Max('column'))['column__max']
        cell_inventory = models.Location.objects.select_related(
                'inventory__product__style',
                'inventory2__product__style',
            ).all(). \
                    filter(rack_id=rack_pk).order_by('-row','column','pk')
        for cell in cell_inventory:
            occupied = [
                (slot, inventory)
                for slot, inventory in enumerate(cell.inventories, start=1)
                if inventory is not None
            ]
            same_product_pair = (
                len(occupied) == 2
                and occupied[0][1].product_id == occupied[1][1].product_id
            )
            cell.pick_grouped = len(occupied) == 1 or same_product_pair
            cell.pick_group_count = len(occupied)
            cell.pick_target_slots = [
                slot for slot, inventory in occupied
                if request_pk
                and str(inventory.request_id) == str(request_pk)
                and inventory.status == models.Inventory.RESERVED
            ]
        context = {
            'cells': cell_inventory,
            'request_pk': request_pk,
            'rack_pk': rack_pk,
            'pick_light_colors': [color['hex'] for color in PICK_LIGHT_COLORS],
            'wled_enabled': models.RackWLEDSettings.objects.filter(rack_id=rack_pk, enabled=True).exists(),
            'rows': rows,
            'columnsrange': range(columns),
        }
        return context


class ProductRestoreView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.Product
    success_url = reverse_lazy("cellar:product-list")

    def test_func(self):
        # return True
        security = 'product-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def post(self, request, *args, **kwargs):   
        #mark rack as inactive
        pk = self.kwargs.get('pk')
        product = get_object_or_404(models.Product, pk=pk)
        product.active = True
        product.save()
        return HttpResponseRedirect(reverse_lazy('cellar:product-list'))


@login_required(login_url='/')
def RackInventoryView(request):
    anonymous_or_real(request)
    accessible_cellars = models.CellarUser.objects.filter(
        user=request.user,
        active=True,
    ).values_list('cellar_id', flat=True)
    available_racks = models.Rack.objects.filter(active=True).filter(
        Q(cellar_id__in=accessible_cellars) | Q(cellar__isnull=True)
    )
    rack = available_racks.filter(
        pk=request.session.get('rack'),
    ).first()
    if rack is None:
        rack = available_racks.order_by('pk').first()
    if rack is None:
        return render(request, 'cellar/setup_required.html')

    request.session['rack'] = rack.pk
    if rack.cellar_id is not None:
        request.session['cellar'] = rack.cellar_id
    rack_pk = rack.pk
    qs = models.Location.objects.filter(rack=rack_pk)
    dimensions = qs.aggregate(rows=Max('row'), columns=Max('column'))
    rows = dimensions['rows']
    columns = dimensions['columns']
    cell_inventory = qs.select_related(
        'inventory__product__style',
        'inventory2__product__style',
    ).order_by('-row', 'column')
    for cell in cell_inventory:
        occupied = [inventory for inventory in cell.inventories if inventory is not None]
        cell.grouped_display = len(occupied) == 1 or (
            len(occupied) == 2 and occupied[0].product_id == occupied[1].product_id
        )
        cell.display_bottle_count = len(occupied)
        cell.display_bottle = occupied[0] if occupied else None
    active_pick_list = models.Request.objects.filter(
        cellar_id=request.session.get('cellar'),
        active=True,
        inventory_request__status=models.Inventory.RESERVED,
    ).distinct().order_by('pk').first()
    inventory_products = models.Product.objects.filter(
        Q(inventory_product__location_inventory__rack=rack)
        | Q(inventory_product__location_inventory2__rack=rack),
        active=True,
    ).distinct()
    product_filter = filters.ProductFilterEx(request.GET, queryset=inventory_products)
    matching_product_ids = set(product_filter.qs.values_list('pk', flat=True))
    search_query = request.GET.get('ex', '').strip()
    matching_cell_ids = set()
    if search_query:
        matching_cell_ids = set(
            models.Location.objects.filter(rack=rack).filter(
                Q(inventory__product_id__in=matching_product_ids)
                | Q(inventory2__product_id__in=matching_product_ids)
            ).values_list('pk', flat=True)
        )
    return render(request, 'cellar/rack_inventoryview.html', {
        'cells': cell_inventory,
        'rack': rack,
        'wled_enabled': models.RackWLEDSettings.objects.filter(rack=rack, enabled=True).exists(),
        'rows': rows,
        'columnsrange': range(columns),
        'search_query': search_query,
        'matching_product_ids': matching_product_ids,
        'matching_cell_ids': matching_cell_ids,
        'active_pick_list': active_pick_list,
    })

class ProductFilterExListView(LoginRequiredMixin,UserPassesTestMixin,ListView):
    login_url = '/'
    def test_func(self):
        # return True
        anonymous_or_real(self.request)
        security = 'product-list'
        return has_access2(app_name, security, self.request.user)

    def get_context_data(self, **kwargs):
        filter = filters.ProductResearchFilter(self.request.GET, queryset=self.object_list)
        filtered_products = filter.qs if filter.form.is_valid() else self.object_list.none()
        table = tables.ProductTableShifter(data=filtered_products)
        if not any(self.request.GET.get(name, '').strip() for name in ('research', 'drinking_window_start', 'drinking_window_end', 'drinkable_now')):
            table.columns.hide('drinking_window_start')
            table.columns.hide('drinking_window_end')

        django_tables2.RequestConfig(self.request, paginate=False).configure(table)
        
        context = super(ProductFilterExListView, self).get_context_data(**kwargs)
        context['filter'] = filter
        context['table'] = table
        context['filtered_product_count'] = filtered_products.count()
        if 'archived' in self.request.path:
            context['archived'] = True
        return context
    
    def get_queryset(self):
        if 'archived' in self.request.path:
            active = False
        else:
            active = True

        queryset = models.Product.objects.filter(
            cellar_id=self.request.session['cellar'],
            active=active,
        ).select_related('style', 'csr').annotate(
            instock=Count(
                'inventory_product',
                filter=Q(inventory_product__status=models.Inventory.INSTOCK),
            ),
            unracked=Count(
                'inventory_product',
                filter=Q(inventory_product__status=models.Inventory.UNRACKED),
            ),
            reserved=Count(
                'inventory_product',
                filter=Q(inventory_product__status=models.Inventory.RESERVED),
            ),
        )

        return queryset

def _matched_product_fields(extracted, cellar):
    fields = {}
    for field_name in ('name', 'vinyard', 'producer_url'):
        value = extracted.get(field_name)
        if isinstance(value, str) and value.strip():
            fields[field_name] = value.strip()[:200]

    year = extracted.get('year')
    if isinstance(year, str):
        normalized_year = year.strip()
        if normalized_year.upper().replace(' ', '') in {'NV', 'N/V', 'NOVINTAGE', 'NONVINTAGE', 'NON-VINTAGE'}:
            fields['year'] = 'NV'
        else:
            try:
                numeric_year = int(normalized_year)
            except (TypeError, ValueError):
                numeric_year = None
            if numeric_year is not None and 1950 <= numeric_year <= 2100:
                fields['year'] = str(numeric_year)
    elif isinstance(year, int) and 1950 <= year <= 2100:
        fields['year'] = str(year)

    year_defaulted = 'year' not in fields
    if year_defaulted:
        fields['year'] = 'NV'

    barcode = extracted.get('barcode')
    if isinstance(barcode, str):
        barcode = barcode.strip()
        if barcode and len(barcode) <= 32 and barcode.isascii() and barcode.isdigit():
            fields['barcode'] = barcode

    volume = extracted.get('bottle_volume_ml')
    if not isinstance(volume, bool) and valid_bottle_volume(str(volume)):
        fields['bottle_volume_ml'] = int(volume)

    style_name = extracted.get('style')
    if isinstance(style_name, str) and style_name.strip():
        style_query = models.Style.objects.filter(active=True, name__iexact=style_name.strip())
        style = style_query.filter(cellar=cellar).first() or style_query.filter(cellar__isnull=True).first()
        if style is not None:
            fields['style'] = style.pk

    region_values = {
        field_name: extracted.get(field_name).strip()
        for field_name in ('country', 'state', 'region')
        if isinstance(extracted.get(field_name), str) and extracted[field_name].strip()
    }
    if len(region_values) == 3:
        region_query = models.CountryStateRegion.objects.filter(
            active=True,
            country__iexact=region_values['country'],
            state__iexact=region_values['state'],
            region__iexact=region_values['region'],
        )
        region = region_query.filter(cellar=cellar).first() or region_query.filter(cellar__isnull=True).first()
        if region is not None:
            fields['csr'] = region.pk

    raw_confidence = extracted.get('confidence')
    if not isinstance(raw_confidence, dict):
        raw_confidence = {}
    confidence = {}
    for key, value in raw_confidence.items():
        if key not in {'name', 'year', 'vinyard', 'country', 'state', 'region', 'style', 'producer_url', 'barcode', 'bottle_volume_ml'}:
            continue
        if key == 'year' and year_defaulted:
            continue
        try:
            confidence[key] = max(0, min(1, float(value)))
        except (TypeError, ValueError):
            continue
    return {
        'fields': fields,
        'year_defaulted': year_defaulted,
        'suggestions': {
            'style': extracted.get('style'),
            'region': extracted.get('region'),
            'country': extracted.get('country'),
            'state': extracted.get('state'),
        },
        'confidence': confidence,
        'raw_text': extracted.get('raw_text') if isinstance(extracted.get('raw_text'), str) else '',
    }


@login_required(login_url='/')
@require_POST
def ProductLabelAnalyzeView(request):
    product_id = request.POST.get('product_id', '').strip()
    permission = 'product-update' if product_id else 'product-add'
    if not has_access2(app_name, permission, request.user):
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)

    cellar = get_object_or_404(models.Cellar, pk=request.session.get('cellar'), active=True)
    if not request.user.is_staff and not models.CellarUser.objects.filter(
        cellar=cellar, user=request.user, active=True,
    ).exists():
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)

    saved_images = {}
    if product_id:
        if not product_id.isascii() or not product_id.isdigit() or len(product_id) > 18:
            return JsonResponse({'status': 'ERROR', 'message': 'Invalid product.'}, status=400)
        product = get_object_or_404(models.Product, pk=int(product_id), cellar=cellar)
        saved_images = {image.side: image for image in product.label_images.all()}

    for side, _ in models.ProductLabelImage.SIDE_CHOICES:
        if len(request.FILES.getlist(f'{side}_label_image')) > 1:
            return JsonResponse({'status': 'ERROR', 'message': 'Choose only one image for each label view.'}, status=400)

    def read_image(image, label):
        if image.content_type not in SUPPORTED_IMAGE_TYPES:
            return None, JsonResponse(
                {'status': 'ERROR', 'message': f'Use a JPEG, PNG, or WebP image for the {label} label.'},
                status=415,
            )
        if image.size > MAX_IMAGE_BYTES:
            return None, JsonResponse(
                {'status': 'ERROR', 'message': f'The {label} label is too large. Use an image under 8 MB.'},
                status=413,
            )
        image_bytes = image.read(MAX_IMAGE_BYTES + 1)
        if len(image_bytes) > MAX_IMAGE_BYTES:
            return None, JsonResponse(
                {'status': 'ERROR', 'message': f'The {label} label is too large. Use an image under 8 MB.'},
                status=413,
            )
        return (image_bytes, image.content_type), None

    def read_saved_image(image, label):
        import mimetypes
        content_type, _ = mimetypes.guess_type(image.image.name)
        if content_type not in SUPPORTED_IMAGE_TYPES:
            return None, JsonResponse({'status': 'ERROR', 'message': f'The saved {label} label is not a JPEG, PNG, or WebP image.'}, status=415)
        try:
            with image.image.open('rb') as image_file:
                image_bytes = image_file.read(MAX_IMAGE_BYTES + 1)
        except (FileNotFoundError, OSError):
            return None, JsonResponse({'status': 'ERROR', 'message': f'The saved {label} label could not be read.'}, status=404)
        if len(image_bytes) > MAX_IMAGE_BYTES:
            return None, JsonResponse({'status': 'ERROR', 'message': f'The saved {label} label is too large. Use an image under 8 MB.'}, status=413)
        return (image_bytes, content_type), None

    image_data = []
    for side, label in models.ProductLabelImage.SIDE_CHOICES:
        uploaded = request.FILES.get(f'{side}_label_image')
        if side == models.ProductLabelImage.FRONT and not uploaded:
            uploaded = request.FILES.get('label_image')
        saved = saved_images.get(side)
        if uploaded:
            data, error_response = read_image(uploaded, label)
        elif saved:
            data, error_response = read_saved_image(saved, label)
        else:
            continue
        if error_response:
            return error_response
        image_data.append(data)
    if not image_data:
        return JsonResponse({'status': 'ERROR', 'message': 'Choose or save at least one label image.'}, status=400)

    front_data = image_data[0]
    back_data = image_data[1] if len(image_data) > 1 else None
    try:
        if back_data:
            options = {'back_image_bytes': back_data[0], 'back_content_type': back_data[1]}
            if len(image_data) > 2:
                options['additional_images'] = image_data[2:]
            extracted = extract_product_from_image(front_data[0], front_data[1], **options)
        else:
            extracted = extract_product_from_image(front_data[0], front_data[1])
    except VisionConfigurationError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=503)
    except VisionAPIError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=502)

    return JsonResponse({'status': 'OK', **_matched_product_fields(extracted, cellar)})


@login_required(login_url='/')
@require_POST
def ProductWineResearchView(request):
    if not (has_access2(app_name, 'product-add', request.user) or
            has_access2(app_name, 'product-update', request.user)):
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)

    cellar = get_object_or_404(models.Cellar, pk=request.session.get('cellar'), active=True)
    if not request.user.is_staff and not models.CellarUser.objects.filter(
        cellar=cellar, user=request.user, active=True,
    ).exists():
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)

    identity = {
        'name': request.POST.get('name', '').strip()[:200],
        'vinyard': request.POST.get('vinyard', '').strip()[:200],
        'year': request.POST.get('year', '').strip()[:10],
        'region': request.POST.get('region', '').strip()[:300],
    }
    barcode = request.POST.get('barcode', '').strip()
    if barcode and (len(barcode) > 32 or not barcode.isascii() or not barcode.isdigit()):
        return JsonResponse({'status': 'ERROR', 'message': 'Enter barcode digits only, up to 32 digits.'}, status=400)
    identity['barcode'] = barcode
    if not identity['name']:
        return JsonResponse({'status': 'ERROR', 'message': 'Enter the wine name before searching.'}, status=400)
    if not identity['year']:
        return JsonResponse({'status': 'ERROR', 'message': 'Enter the vintage or NV before searching.'}, status=400)

    categories = request.POST.getlist('categories') if 'categories' in request.POST else ['cellaring']
    if not categories or len(categories) != len(set(categories)) or any(category not in RESEARCH_FIELDS for category in categories):
        return JsonResponse({'status': 'ERROR', 'message': 'Select at least one valid research category.'}, status=400)
    volume = request.POST.get('bottle_volume_ml', '').strip()
    if 'pricing' in categories and not valid_bottle_volume(volume):
        return JsonResponse({'status': 'ERROR', 'message': 'Enter the bottle size in millilitres to research prices.'}, status=400)
    identity['categories'] = categories
    identity['bottle_volume_ml'] = volume if 'pricing' in categories else ''

    try:
        result = find_wine_details(identity)
    except WineResearchError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=502)
    return JsonResponse({'status': 'OK', **result})


def _validate_saved_label_uploads(request, form):
    if request.POST.get('save_label_images') != 'on':
        return True
    valid = True
    for side, label in models.ProductLabelImage.SIDE_CHOICES:
        uploads = request.FILES.getlist(f'{side}_label_image')
        if len(uploads) > 1:
            form.add_error(None, f'Choose only one image for the {label.lower()} label.')
            valid = False
        for uploaded in uploads:
            if uploaded.content_type not in SUPPORTED_IMAGE_TYPES:
                form.add_error(None, f'Use a JPEG, PNG, or WebP image for the {label.lower()} label.')
                valid = False
            elif uploaded.size > MAX_IMAGE_BYTES:
                form.add_error(None, f'The {label.lower()} label is too large. Use an image under 8 MB.')
                valid = False
    return valid


class ProductCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    login_url = '/'
    form_class= forms.Product_Form
    model = models.Product

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['label_view_choices'] = models.ProductLabelImage.SIDE_CHOICES
        context['vision_enabled'] = bool(
            settings.VISION_API_KEY.strip()
            and settings.VISION_API_URL.strip()
            and settings.VISION_MODEL.strip()
        )
        return context
    
    def test_func(self):
        # return True
        security = 'product-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_initial(self):
        cellar= get_object_or_404(models.Cellar, pk=self.request.session['cellar'])     
        initial = super().get_initial()
        initial['cellar'] = cellar
        return initial
    
    def get_form_kwargs(self):
        kwargs = super(ProductCreateView, self).get_form_kwargs()
        kwargs['cellar'] = self.request.session['cellar']
        return kwargs

    def form_invalid(self, form):
        response = super().form_invalid(form)
        qd = self.get_form_kwargs()['data']
        myDict = qd.dict()
        queryset = models.Product.objects.filter(name=myDict['name'], year=myDict['year'],cellar=myDict['cellar'])
        if queryset.count() == 1:
            #it is a duplicate so send the user to the update screen
            prod = queryset[0]
            prod.active = True
            prod.save()
            
            target = reverse('cellar:product-update', args=[prod.pk])
            return HttpResponseRedirect(target) 
        return response
    
    def form_valid(self, form):
        cellar = get_object_or_404(models.Cellar, pk=self.request.session.get('cellar'), active=True)
        if form.cleaned_data['cellar'].pk != cellar.pk:
            form.add_error('cellar', 'The product must belong to the active cellar.')
            return self.form_invalid(form)
        if not _validate_saved_label_uploads(self.request, form):
            return self.form_invalid(form)

        style = form.cleaned_data.get('style')
        new_style_name = None
        if self.request.POST.get('create_style') == 'on':
            new_style_name = self.request.POST.get('create_style_name', '').strip()
            if not new_style_name or len(new_style_name) > 200:
                form.add_error(None, 'Enter a valid name for the new style.')
            else:
                existing_style = models.Style.objects.filter(name__iexact=new_style_name).first()
                if existing_style:
                    if not existing_style.active or existing_style.cellar_id not in (None, cellar.pk):
                        form.add_error(None, 'A style with this name already exists but is not available in this cellar.')
                    else:
                        style = existing_style

        region = form.cleaned_data.get('csr')
        new_region_values = None
        if self.request.POST.get('create_region') == 'on':
            region_values = tuple(
                self.request.POST.get(f'create_region_{field}', '').strip()
                for field in ('country', 'state', 'region')
            )
            if not all(region_values) or any(len(value) > 100 for value in region_values):
                form.add_error(None, 'A new region needs a valid country, state, and region name.')
            else:
                country, state, region_name = region_values
                matching_regions = models.CountryStateRegion.objects.filter(
                    country__iexact=country,
                    state__iexact=state,
                    region__iexact=region_name,
                )
                existing_region = matching_regions.filter(active=True).filter(
                    Q(cellar_id=cellar.pk) | Q(cellar__isnull=True),
                ).first()
                archived_region = matching_regions.filter(cellar=cellar, active=False).first()
                if existing_region:
                    region = existing_region
                elif archived_region:
                    form.add_error(None, 'This region already exists in the cellar but is archived.')
                else:
                    new_region_values = region_values

        if form.errors:
            return self.form_invalid(form)

        with transaction.atomic():
            if new_style_name and style is None:
                style = models.Style.objects.create(name=new_style_name, cellar=cellar)
            if new_region_values:
                region = models.CountryStateRegion.objects.create(
                    cellar=cellar,
                    country=new_region_values[0],
                    state=new_region_values[1],
                    region=new_region_values[2],
                )
            self.object = form.save(commit=False)
            self.object.cellar = cellar
            self.object.style = style
            self.object.csr = region
            self.object.save()
            form.save_m2m()
        save_images = self.request.POST.get('save_label_images') == 'on'
        if save_images:
            from django.core.files.base import ContentFile
            for side, _ in models.ProductLabelImage.SIDE_CHOICES:
                uploaded = self.request.FILES.get(f'{side}_label_image')
                if uploaded:
                    image_record, _ = models.ProductLabelImage.objects.update_or_create(
                        product=self.object,
                        side=side,
                        defaults={'uploaded_by': self.request.user},
                    )
                    image_record.image.save(uploaded.name, ContentFile(uploaded.read(MAX_IMAGE_BYTES + 1)), save=True)
        target = reverse('cellar:purchase-add', args=[self.object.pk])
        return HttpResponseRedirect(target)

@login_required(login_url='/')
def ProductLabelImageView(request, pk):
    image_record = get_object_or_404(models.ProductLabelImage.objects.select_related('product', 'product__cellar'), pk=pk)
    cellar = get_object_or_404(models.Cellar, pk=request.session.get('cellar'))
    if image_record.product.cellar_id != cellar.pk:
        return HttpResponseForbidden('This label image belongs to another cellar.')
    if not models.CellarUser.objects.filter(cellar=cellar, user=request.user, active=True).exists() and not request.user.is_staff:
        return HttpResponseForbidden('Access denied.')
    try:
        image_record.image.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('Label image not found')
    return FileResponse(image_record.image.file, filename=image_record.image.name)


class ProductUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    model = models.Product
    success_url = reverse_lazy("cellar:product-list")
    form_class= forms.Product_Update_Form
    def test_func(self):
        # return True
        security = 'product-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


    def get_form_kwargs(self):
        kwargs = super(ProductUpdateView, self).get_form_kwargs()
        kwargs['cellar'] = self.request.session['cellar']
        return kwargs

    def get_queryset(self):
        cellar_id = self.request.session.get('cellar')
        if not self.request.user.is_staff and not models.CellarUser.objects.filter(
            cellar_id=cellar_id, user=self.request.user, active=True,
        ).exists():
            return models.Product.objects.none()
        return super().get_queryset().filter(cellar_id=cellar_id)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        images = {image.side: image for image in self.object.label_images.select_related('uploaded_by').all()}
        context['label_view_choices'] = models.ProductLabelImage.SIDE_CHOICES
        context['label_images'] = {side: images[side] for side, _ in models.ProductLabelImage.SIDE_CHOICES if side in images}
        context['removed_label_sides'] = self.request.POST.getlist('remove_label_sides')
        context['vision_enabled'] = bool(
            settings.VISION_API_KEY.strip()
            and settings.VISION_API_URL.strip()
            and settings.VISION_MODEL.strip()
        )
        return context

    def form_valid(self, form):
        if form.cleaned_data['cellar'].pk != self.object.cellar_id:
            form.add_error('cellar', 'The product must remain in its current cellar.')
            return self.form_invalid(form)
        if not _validate_saved_label_uploads(self.request, form):
            return self.form_invalid(form)
        with transaction.atomic():
            self.object = form.save()
            sides = set(self.request.POST.getlist('remove_label_sides')) & {side for side, _ in models.ProductLabelImage.SIDE_CHOICES}
            _delete_product_label_images(self.object.label_images.filter(side__in=sides))
            if self.request.POST.get('save_label_images') == 'on':
                from django.core.files.base import ContentFile
                for side, _ in models.ProductLabelImage.SIDE_CHOICES:
                    uploaded = self.request.FILES.get(f'{side}_label_image')
                    if uploaded:
                        image_record, _ = models.ProductLabelImage.objects.update_or_create(
                            product=self.object,
                            side=side,
                            defaults={'uploaded_by': self.request.user},
                        )
                        old_storage = image_record.image.storage
                        old_name = image_record.image.name
                        image_record.image.save(uploaded.name, ContentFile(uploaded.read(MAX_IMAGE_BYTES + 1)), save=True)
                        if old_name and old_name != image_record.image.name:
                            _schedule_label_file_deletion(old_storage, old_name)
            return super().form_valid(form)

class ProductCopyView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    login_url = '/'
    model = models.Product
    form_class= forms.Product_Form
    success_url = reverse_lazy('cellar:product-list')
    def test_func(self):
        # return True
        security = 'product-copy'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

          
    def get_initial(self):
        # Get the object to copy from the URL parameter
        obj_to_copy = get_object_or_404(models.Product, pk=self.kwargs['pk'])
        # Create a dictionary of the object's fields and values
        try:
            copied_year = str(int(str(obj_to_copy.year).strip()) + 1)
        except (TypeError, ValueError):
            copied_year = obj_to_copy.year
        initial_data = {
            'name': obj_to_copy.name,
            'year': copied_year,
            'bottle_volume_ml': obj_to_copy.bottle_volume_ml,
            'vinyard': obj_to_copy.vinyard,
            'csr': obj_to_copy.csr,
            'style': obj_to_copy.style,
            'current_value': obj_to_copy.current_value,
            'producer_url': obj_to_copy.producer_url,
            'cellar': obj_to_copy.cellar,
        }
        return initial_data

    def form_valid(self, form):
        self.object = form.save()
        # Navigate to the purchase form
        # remember the import: from django.http import HttpResponseRedirect
        target = reverse('cellar:purchase-add', args=[self.object.pk])
        return HttpResponseRedirect(target) 
    
def _schedule_label_file_deletion(storage, filename):
    def delete_file():
        if not models.ProductLabelImage.objects.filter(image=filename).exists():
            storage.delete(filename)
    transaction.on_commit(delete_file)


def _delete_product_label_images(images):
    for image in images:
        storage, filename = image.image.storage, image.image.name
        image.delete()
        if filename:
            _schedule_label_file_deletion(storage, filename)


class ProductDeleteView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.Product

    success_url = reverse_lazy("cellar:product-list")
    def test_func(self):
        # return True
        security = 'product-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def post(self, request, *args, **kwargs):   
        #mark rack as inactive
        pk = self.kwargs.get('pk')
        cellar_id = request.session.get('cellar')
        if not request.user.is_staff and not models.CellarUser.objects.filter(
            cellar_id=cellar_id, user=request.user, active=True,
        ).exists():
            return HttpResponseForbidden('Access denied.')
        product = get_object_or_404(models.Product, pk=pk, cellar_id=cellar_id)
        with transaction.atomic():
            product.active = False
            product.save(update_fields=['active'])
            if request.POST.get('delete_label_images') == 'on':
                _delete_product_label_images(product.label_images.all())

        return HttpResponseRedirect(reverse_lazy('cellar:product-list'))

class StyleCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    login_url = '/'
    form_class= forms.Style_Form
    model = models.Style
    success_url = reverse_lazy("cellar:style-list")
    
    def test_func(self):
        # return True
        security = 'style-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_initial(self):
        cellar= get_object_or_404(models.Cellar, pk=self.request.session['cellar'])     
        initial = super().get_initial()
        # if 'Cellar_Admin' in self.request.session['role']:
        #     initial['cellar'] = cellar
        return initial

class StyleUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    model = models.Style
    success_url = reverse_lazy("cellar:style-list")
    form_class= forms.Style_Form
    def test_func(self):
        # return True
        security = 'style-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


class StyleDeleteView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.Style

    success_url = reverse_lazy("cellar:style-list")
    def test_func(self):
        # return True
        security = 'style-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


    def post(self, request, *args, **kwargs):   
        pk = self.kwargs.get('pk')
        obj = get_object_or_404(models.Style, pk=pk)
        obj.active = False
        obj.save()
        return HttpResponseRedirect(reverse_lazy('cellar:style-list'))


class StyleListView(LoginRequiredMixin,UserPassesTestMixin,django_tables2.SingleTableView):
    login_url = '/'
    table_class = tables.StyleTable
    table_pagination = False

    def test_func(self):
        security = 'style-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_queryset(self):
        queryset = models.Style.objects.filter(
            Q(cellar_id=self.request.session.get('cellar')) | Q(cellar__isnull=True)
        )
        for term in self.request.GET.get('ex', '').split():
            queryset = queryset.filter(Q(name__icontains=term) | Q(description__icontains=term))
        return queryset


class CSRCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):
    login_url = '/'
    form_class= forms.CSR_Form
    model = models.CountryStateRegion
    success_url = reverse_lazy("cellar:csr-list")
    
    def test_func(self):
        # return True
        security = 'csr-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_initial(self):
        cellar= get_object_or_404(models.Cellar, pk=self.request.session['cellar'])     
        initial = super().get_initial()
        if getattr(self.request, 'active_cellar_role', None) and self.request.active_cellar_role.name in ('Full Access', 'Admin'):
           initial['cellar'] = cellar
        return initial


class CSRUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    form_class= forms.CSR_Form
    model = models.CountryStateRegion
    success_url = reverse_lazy("cellar:csr-list")
    def test_func(self):
        # return True
        security = 'csr-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


class CSRDeleteView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.CountryStateRegion
#    template_name = "cellar/csr_confirm_delete.html"

#do not delete, archive

    success_url = reverse_lazy("cellar:csr-list")
    def test_func(self):
        # return True
        security = 'csr-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def post(self, request, *args, **kwargs):   
        #mark rack as inactive
        pk = self.kwargs.get('pk')
        obj = get_object_or_404(models.CountryStateRegion, pk=pk)
        obj.active = False
        obj.save()
        return HttpResponseRedirect(reverse_lazy('cellar:csr-list'))

# class CSRListView(LoginRequiredMixin,UserPassesTestMixin,django_tables2.SingleTableView):
#     login_url = '/'
#     template_name = "cellar/csr_list.html"
#     table_class = tables.CSRTable
#     def test_func(self):
#         security = ''
#         anonymous_or_real(self.request)
#         if 'Cellar_Admin' in self.request.session['role'] or 'Admin' in self.request.session['role']:
#             return True
#         else:
#             return False

#     def get_queryset(self):
#         queryset = models.CountryStateRegion.objects.filter(Q(cellar__id=self.request.session['cellar']) | Q(cellar__id__isnull=True))
#         return queryset

class CSRFilterExListView(LoginRequiredMixin,UserPassesTestMixin,ListView):
    login_url = '/'


    def test_func(self):
        # return True
        anonymous_or_real(self.request)
        security = 'csr-list'
        return has_access2(app_name, security, self.request.user)

    def get_context_data(self, **kwargs):
        filter = filters.CSRFilterEx(self.request.GET, queryset=self.object_list)
        table = tables.CSRTable(data=filter.qs)

        django_tables2.RequestConfig(self.request, paginate=False).configure(table)
        
        context = super(CSRFilterExListView, self).get_context_data(**kwargs)
        context['filter'] = filter
        context['table'] = table

        return context
    def get_queryset(self):
        # if 'Cellar_Admin' in self.request.session['role']:
        #     queryset = models.CountryStateRegion.objects.prefetch_related().filter(Q(cellar__id=self.request.session['cellar']) | Q(cellar__id__isnull=True))
        # else:
        #     queryset = models.CountryStateRegion.objects.prefetch_related().filter()
        queryset = models.CountryStateRegion.objects.prefetch_related().filter()
        return queryset

class PurchaseListView(LoginRequiredMixin,UserPassesTestMixin,django_tables2.SingleTableView):
    login_url = '/'
    table_class = tables.PurchaseTable
    def test_func(self):
        # return True
        security = 'purchase-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

            
    def get_queryset(self, **kwargs):
        pk = self.kwargs.get('pk',None)
        if pk:
            qs = models.Purchase.objects.filter(product__pk=pk)
        else:
            qs = models.Purchase.objects.prefetch_related('product').filter(product__cellar__pk=self.request.session['cellar'])
        return qs

class PurchaseFilterExListView(LoginRequiredMixin,ListView):
    login_url = '/'

    def test_func(self):
        # return True
        security = 'purchase-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)
        
    def get_context_data(self, **kwargs):
        filter = filters.PurchaseFilterEx(self.request.GET, queryset=self.object_list)
        table = tables.PurchaseTable(data=filter.qs)

        django_tables2.RequestConfig(self.request,paginate={"per_page": 20} ).configure(table )
        
        context = super(PurchaseFilterExListView, self).get_context_data(**kwargs)
        context['filter'] = filter
        context['table'] = table

        return context
    def get_queryset(self):
        qs = models.Purchase.objects.select_related('product')
        return qs

# class PurchaseFilterView(LoginRequiredMixin,UserPassesTestMixin,ListView):
#     login_url = '/'
#     #model = models.Purchase
#     table_clase = tables.PurchaseTable
#     def test_func(self):
#         security = 
#         anonymous_or_real(self.request)
#         if 'Cellar_Guest' in self.request.session['role']:
#             return True
#         else:
#             return False

#     def get_queryset(self):
#         qs = models.Purchase.objects.select_related('product')
#         return qs

class PurchaseCreateView(LoginRequiredMixin,UserPassesTestMixin,CreateView):

    login_url = '/'
    model = models.Purchase
    form_class= forms.Purchase_Form
    success_url = reverse_lazy("cellar:product-list")
    
    def test_func(self):
        # return True
        security = 'purchase-add'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

    def get_initial(self):
        initial = super().get_initial()
        pk=self.kwargs['pk']
        # obj = get_object_or_404(models.Product, pk=pk)
        # initial['name'] = obj.__str__
        initial['product'] = pk
        initial['volume'] = 6
        initial['cellar'] = self.request.session['cellar']
        return initial

class PurchaseUpdateView(LoginRequiredMixin,UserPassesTestMixin,UpdateView):
    login_url = '/'
    model = models.Purchase
    form_class= forms.Purchase_Update_Form
    def test_func(self):
        # return True
        security = 'purchse-update'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

class PurchaseDeleteView(LoginRequiredMixin,UserPassesTestMixin,View):
    login_url = '/'
    model = models.Purchase
    success_url = reverse_lazy("cellar:product-list")

    def test_func(self):
        # return True
        security = 'purchase-delete'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)


    def post(self, request, *args, **kwargs):   
        #mark rack as inactive
        pk = self.kwargs.get('pk')
        obj = get_object_or_404(models.Purchase, pk=pk)
        obj.active = False

        #update instock records to Unracked
        #mark inventory deleted
        qs = models.Inventory.objects \
                         .filter(purchase_id=pk) \
                         .update(status='X')
        #remove inventory from location
        qs = models.Location.objects \
                        .filter(inventory__purchase_id = pk) \
                        .update(inventory=None)
        #remove inventory from inventory location
        qs = models.InventoryLocation.objects \
                        .filter(inventory__purchase_id=pk) \
                        .update(inventory=None)
        obj.save()


        return HttpResponseRedirect(reverse_lazy('product-list'))

class RequestListView(LoginRequiredMixin,UserPassesTestMixin,django_tables2.SingleTableView):
    login_url = '/'
    table_class = tables.RequestTable
    def test_func(self):
        # return True
        security = 'request-list'
        anonymous_or_real(self.request)
        return has_access2(app_name, security, self.request.user)

        
    def get_queryset(self):
        qs = models.Request.objects.filter(cellar_id=self.request.session['cellar']).annotate(
            supplied=Count('inventory_request', filter=Q(inventory_request__status=models.Inventory.SUPPLIED)),
            declined=Count('inventory_request', filter=Q(inventory_request__status=models.Inventory.DECLINED)),
            reserved=Count('inventory_request', filter=Q(inventory_request__status=models.Inventory.RESERVED)),
            returned=Count('inventory_request', filter=Q(inventory_request__status=models.Inventory.RETURNED)),
        )
        show_all = self.kwargs.get('requests') == 'all' or self.request.resolver_match.url_name == 'request-list-all'
        if not show_all:
            qs = qs.filter(active=True, reserved__gt=0)
        return qs

@login_required(login_url='/')
def RequestUpdateView(request,pk):
    qs1 = models.Request.objects.filter(pk=pk).all()
    qs2 = models.RequestInventory.objects.filter(request=pk).select_related(
        'inventory__product', 'location__rack', 'location__inventory', 'location__inventory2',
    )
    pick_rack_id = qs2.filter(
        inventory__status=models.Inventory.RESERVED, location__rack__active=True,
    ).order_by('location__rack_id').values_list('location__rack_id', flat=True).first()

    request1 = tables.RequestdetailTable(qs1, prefix="1-")
    django_tables2.RequestConfig(request, paginate=False).configure(request1)

    inventory2 = tables.RequestInventoryTable(qs2, prefix="2-")
    django_tables2.RequestConfig(request, paginate=False).configure(inventory2)

    return render(
        request,
        'cellar/request_detail.html',
        {
            "request1": request1,
            "inventory2": inventory2,
            "pick_rack_id": pick_rack_id,
        },
    )


def close_pick_list_if_complete(pick_list):
    if not pick_list.inventory_request.filter(status=models.Inventory.RESERVED).exists():
        models.Request.objects.filter(pk=pick_list.pk).update(active=False)


@login_required(login_url='/')
@require_POST
@transaction.atomic
def ProductUseUnrackedView(request, pk):
    role = getattr(request, 'active_cellar_role', None)
    if not role or not (role.name == 'Full Access' or (role.name == 'Admin' and request.user.is_staff)):
        return HttpResponseForbidden('Full access is required.')

    cellar = get_object_or_404(
        models.Cellar.objects.filter(
            Q(owner=request.user) | Q(cellaruser_cellar__user=request.user, cellaruser_cellar__active=True),
        ).distinct(),
        pk=request.session.get('cellar'),
    )
    product = get_object_or_404(models.Product, pk=pk, cellar=cellar, active=True)
    try:
        volume = int(request.POST.get('volume', ''))
    except (TypeError, ValueError):
        volume = 0
    if volume < 1:
        messages.error(request, 'Choose at least one bottle.')
        return redirect('cellar:product-list')

    available = models.Inventory.objects.filter(
        cellar=cellar,
        product=product,
        status=models.Inventory.UNRACKED,
        request__isnull=True,
    ).exclude(
        Q(location_inventory__isnull=False) | Q(location_inventory2__isnull=False),
    ).order_by('pk')
    available_count = available.count()
    if volume > available_count:
        messages.error(request, 'Not enough unracked bottles are available.')
        return redirect('cellar:product-list')
    bottles = list(available.select_for_update()[:volume])
    if len(bottles) != volume:
        messages.error(request, 'Not enough unracked bottles are available.')
        return redirect('cellar:product-list')

    pick_list = models.Request.objects.create(cellar=cellar, active=False)
    actioned_at = timezone.now()
    for bottle in bottles:
        bottle.status = models.Inventory.SUPPLIED
        bottle.request = pick_list
        bottle.last_actioned = actioned_at
        bottle.last_actioned_by = request.user
    models.Inventory.objects.bulk_update(
        bottles,
        ['status', 'request', 'last_actioned', 'last_actioned_by'],
    )
    models.RequestInventory.objects.bulk_create([
        models.RequestInventory(request=pick_list, inventory=bottle)
        for bottle in bottles
    ])

    messages.success(request, f'{volume} unracked bottle(s) marked used.')
    return redirect('cellar:product-list')


@login_required(login_url='/')
@transaction.atomic
def RequestProductView(request,pk):
    if not has_access2(app_name, 'product-list', request.user):
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if request.method != 'POST' or not is_ajax:
        return HttpResponseBadRequest('Invalid request')

    try:
        payload = json.load(request).get('payload', {})
        volume = int(payload.get('volume', 1))
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'status': 'ERROR', 'message': 'Invalid bottle quantity.'}, status=400)
    if volume < 1:
        return JsonResponse({'status': 'ERROR', 'message': 'Choose at least one bottle.'}, status=400)

    cellar = get_object_or_404(models.Cellar, pk=request.session.get('cellar'))
    product = get_object_or_404(models.Product, pk=pk, cellar=cellar)
    bottles = list(models.Inventory.objects.select_for_update().filter(
        cellar=cellar,
        product=product,
        status=models.Inventory.INSTOCK,
    ).filter(
        Q(location_inventory__rack__active=True)
        | Q(location_inventory2__rack__active=True)
    ).distinct().prefetch_related(
        'location_inventory__rack',
        'location_inventory2__rack',
    ).order_by('pk')[:volume])
    if len(bottles) != volume:
        return JsonResponse(
            {'status': 'ERROR', 'message': 'Not enough bottles are available.'},
            status=409,
        )

    pick_list = models.Request.objects.filter(
        cellar=cellar,
        active=True,
        inventory_request__status=models.Inventory.RESERVED,
    ).distinct().order_by('pk').first()
    if pick_list is None:
        pick_list = models.Request.objects.create(cellar=cellar, active=True)
    else:
        models.Request.objects.filter(pk=pick_list.pk).update(active=True)

    request_rows = []
    for bottle in bottles:
        location = next((
            item for item in bottle.location_inventory.all()
            if item.rack.active
        ), None)
        if location is None:
            location = next((
                item for item in bottle.location_inventory2.all()
                if item.rack.active
            ), None)
        bottle.status = models.Inventory.RESERVED
        bottle.request = pick_list
        request_rows.append(models.RequestInventory(
            request=pick_list,
            location=location,
            inventory=bottle,
        ))
    models.Inventory.objects.bulk_update(bottles, ['status', 'request'])
    models.RequestInventory.objects.bulk_create(request_rows)

    return JsonResponse({'status': 'OK', 'request_id': pick_list.pk})


def update_cart(request,product_pk,volume):
    cart = request.session.get('cart')
    cartiter = cart  
    found=False

    product = get_object_or_404(models.Product, pk=product_pk)

    if not cart:
        request.session['cart'] = [{"product": product_pk,'name':product.name ,'year':str(product.year),"volume":volume}]
    else:
        for i,line in enumerate(cartiter):
            if str(line["product"]) == str(product.pk):
                cart[i] = {"product": product_pk,'name':product.name ,'year':str(product.year),"volume": int(volume) + int(line['volume'])}
                found = True
                break
        if not found:
            cart.append({"product": product_pk,'name':product.name ,'year':str(product.year),"volume": volume})
        
        request.session['cart'] = cart

@login_required(login_url='/')
def RequestContinueView (request):
    #record the product request
    # def update_cart():
    #     cart = request.session.get('cart')
    #     cartiter = cart  
    #     found=False
    #     volume = request.GET.get('request_volume', 0)
    #     product = request.GET.get('product', 0)
    #     name = request.GET.get('name', 0)
    #     year = request.GET.get('year', 0)
    #     if not cart:
    #         request.session['cart'] = [{"product": product,'name':name ,'year':year,"volume":volume}]
    #         print('new')
    #     else:
    #         for i,line in enumerate(cartiter):
    #             if line["product"] == product:
    #                 print('existing')
    #                 cart[i] = {"product": product,'name':name ,'year':year,"volume": int(volume) + int(line['volume'])}
    #                 found = True
    #                 break
    #         if not found:
    #             print('append')
    #             cart.append({"product": product,'name':name ,'year':year,"volume": volume})
            
    #         request.session['cart'] = cart

    if request.GET.get('action', 0) == 'Update':
        update_cart()
        return redirect(reverse('cellar:product-list'))
    
    elif request.GET.get('action', 0) == 'Clear':
        if request.session.get('cart',None):
            del request.session['cart']
        return redirect(request.META.get('HTTP_REFERER'))
#        return redirect(reverse('product-list'))
    
    elif request.GET.get('action', 0) == 'Finalise':
#        update_cart()
        #create a request record
        #check if a request exists forthis user and append to id, one request per user

        cellar = get_object_or_404(models.Cellar, pk=request.session.get('cellar'))
        requests = models.Request.objects.filter(cellar__pk=request.session['cellar']).prefetch_related('inventory_request').filter(inventory_request__status = 'R').all()

        if requests.exists():
            req =requests[0]
        else:
            req = models.Request(cellar=cellar)
            req.save()
        cart = request.session.get('cart')
        if cart:
            for line in cart:
                bottles = models.Inventory.objects.filter(
                    cellar=cellar,
                    product_id=line['product'],
                    status=models.Inventory.INSTOCK,
                ).filter(
                    Q(location_inventory__rack__active=True)
                    | Q(location_inventory2__rack__active=True)
                ).distinct()[:int(line["volume"])]
                for bottle in bottles:
                    location = models.Location.objects.filter(
                        Q(inventory=bottle) | Q(inventory2=bottle),
                        rack__active=True,
                    ).first()
                    if location is None:
                        continue
                    bottle.status = models.Inventory.RESERVED
                    bottle.request = req
                    bottle.save(update_fields=['status', 'request'])
                    models.RequestInventory.objects.get_or_create(
                        request=req,
                        location=location,
                        inventory=bottle,
                    )
            del request.session['cart']
        return redirect(reverse("cellar:request-list"))

@login_required(login_url='/')
@transaction.atomic
def RequestInventoryReturnView(request,pk):
    inv = get_object_or_404(
        models.Inventory.objects.select_for_update().select_related('product'),
        pk=pk,
    )
    if inv.status == models.Inventory.SUPPLIED and request.method == 'GET':
        request_inventory = models.RequestInventory.objects.filter(
            inventory=inv,
            request_id=inv.request_id,
        ).select_related('location__rack').first()
        original_location = request_inventory.location if request_inventory else None
        original_cell_available = bool(
            original_location
            and original_location.active
            and original_location.rack.active
            and (
                original_location.inventory_id is None
                or (original_location.capacity == 2 and original_location.inventory2_id is None)
            )
        )
        return render(request, 'cellar/request_return.html', {
            'inventory': inv,
            'original_location': original_location,
            'original_cell_available': original_cell_available,
        })

    if request.method != 'POST' and inv.status == models.Inventory.SUPPLIED:
        return HttpResponseBadRequest('Invalid return action')

    request_pk = inv.request_id
    if request_pk is None:
        return HttpResponseBadRequest('Bottle has no pick-list history')
    newinv = copy(inv)
    newinv.request = None
    newinv.last_actioned_by = None
    newinv.pk = None
    if inv.status == models.Inventory.SUPPLIED:
        destination = request.POST.get('destination')
        if destination not in ('original', 'unracked'):
            return HttpResponseBadRequest('Select where to return the bottle')
        try:
            inv, actual_destination = return_supplied_bottle(inv, destination, request.user)
        except InventoryTransitionError as exc:
            return HttpResponseBadRequest(str(exc))
        if actual_destination == 'unracked' and destination == 'original':
            messages.warning(request, 'The original cell is no longer available. The bottle was returned to unracked stock.')
        else:
            messages.success(request, 'Bottle returned to its original cell.' if actual_destination == 'original' else 'Bottle returned to unallocated stock.')

    elif inv.status == models.Inventory.RESERVED:
        inv.status = models.Inventory.INSTOCK
        inv.last_actioned_by = request.user
        newinv.status = models.Inventory.DECLINED
        newinv.last_actioned_by = request.user
        inv.save()
        newinv.save()
    else:
        return HttpResponseBadRequest('Bottle cannot be returned from its current status')
    
    close_pick_list_if_complete(models.Request.objects.get(pk=request_pk))

    return redirect(reverse('cellar:request',args=[request_pk]))

@login_required(login_url='/')
def RequestInventoryPickView(request,pk):
    # update the inventory row to Supplied

    inv = get_object_or_404(models.Inventory, pk=pk)
    request_pk = inv.request.pk
    inv.status = 'S' #supplied
    inv.location = None
    inv.save()
    close_pick_list_if_complete(models.Request.objects.get(pk=request_pk))
    return redirect(reverse('cellar:request-update',args=[request_pk]))

@login_required(login_url='/')
def ProductCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ProductExport.csv"'},
    )
    header=[]
    for f in models.Product._meta.fields:
        if models.Product._meta.get_field(f.name).related_model:
            header.append(f'%s_id' % f.name)
        else:
            header.append(f.name)
    header.append("stock")

    writer = csv.writer(response)
    writer.writerow(header)
    qs = models.Product.objects.filter(cellar_id=request.session.get('cellar')).values_list()
    for r in qs:
        writer.writerow(r)

    return response

@login_required(login_url='/')
def ProductCSVUpload(request):

    if request.method == 'POST':
        csv_file = request.FILES['myfile']
        decoded_file = csv_file.read().decode('utf-8').splitlines()
        reader = csv.DictReader(decoded_file)
        # Process the CSV data here
        for row in reader:
            #update_or_create data.
            #force the cellar to the current selected cellar
            vintage = str(row['year']).strip()
            if vintage.upper().replace(' ', '') in {'NV', 'N/V', 'NO VINTAGE'}:
                vintage = 'NV'
            elif vintage.isdigit() and 1950 <= int(vintage) <= 2100:
                vintage = str(int(vintage))
            else:
                vintage = ''
            obj, created = models.Product.objects.update_or_create(
                cellar_id=request.session.get('cellar'),
                name = row['name'], 
                year = vintage,
                defaults = {
                    'style_id': row['style_id'],
                    'vinyard': row['vinyard'],
                    'csr_id': row.get('csr_id') or None,
                    'current_value': row['current_value'],
                    'producer_url': row['producer_url']
                },
                )
            #create inventory if required
            try:
                add = int(row['stock'])
                for i in range(add):
                    models.Inventory.objects.create(cellar_id=request.session.get('cellar'),product=obj,status='U')
            except:
                pass


        return redirect(reverse('cellar:product-list'))


    return render(request, 'cellar/import.html')    

@login_required(login_url='/')
def StocktakeCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="StocktakeExport.csv"'},
    )

    header = ['Cellar','Product','Year', 'Rack', 'Row', 'Column']

    writer = csv.writer(response)
    writer.writerow(header)
    inventory = models.Inventory.objects.filter(
        cellar_id=request.session.get('cellar'),
        status__in=(models.Inventory.UNRACKED, models.Inventory.INSTOCK, models.Inventory.RESERVED),
    ).select_related('cellar', 'product').prefetch_related(
        'location_inventory__rack',
        'location_inventory2__rack',
    )

    rows = []
    for bottle in inventory:
        location = None
        if bottle.status != models.Inventory.UNRACKED:
            location = next(iter(bottle.location_inventory.filter(rack__active=True)), None)
            if location is None:
                location = next(iter(bottle.location_inventory2.filter(rack__active=True)), None)
        rack_name = location.rack.name if location else 'Unracked'
        row = location.row if location else ''
        column = location.column if location else ''
        rows.append((
            rack_name,
            row if row != '' else -1,
            column if column != '' else -1,
            bottle.cellar.name,
            bottle.product.name,
            bottle.product.year,
            rack_name,
            row,
            column,
        ))

    for row in sorted(rows, key=lambda item: item[:3]):
        writer.writerow(row[3:])

    return response

@login_required(login_url='/')
def InsuranceCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="InsuranceExport.csv"'},
    )

    header = ['Cellar','Product','Year', 'Count', 'Current Value', 'Insurance Value']

    writer = csv.writer(response)
    writer.writerow(header)
    qs = models.Inventory.objects.filter(
        cellar_id=request.session.get('cellar'),
        status__in=(models.Inventory.UNRACKED, models.Inventory.INSTOCK, models.Inventory.RESERVED),
    ).values(
        'cellar__name',
        'product__name',
        'product__year',
        'product__current_value',
    ).annotate(product_count=Count('pk')).order_by(
        'product__name', 'product__year',
    ).values_list(
        'cellar__name',
        'product__name',
        'product__year',
        'product_count',
        'product__current_value',
    )
    
    for r in qs:
        output = list(r)
        output.append(r[3] * r[4])
        writer.writerow(output)

    return response

@login_required(login_url='/')
def UsageCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="UsageExport.csv"'},
    )

    header = ['Cellar','Product','Year', 'Rack', 'last_actioned']

    writer = csv.writer(response)
    writer.writerow(header)
    cellar = models.Cellar.objects.filter(pk=request.session.get('cellar')).first()
    if cellar is None:
        return response
    legacy_locations = models.InventoryLocation.objects.filter(
        inventory_id=OuterRef('pk'), cellar=cellar,
    )
    inventory = models.Inventory.objects.filter(
        Q(cellar=cellar)
        | Q(cellar__isnull=True, request__cellar=cellar)
        | (Q(cellar__isnull=True) & Exists(legacy_locations)),
        status=models.Inventory.SUPPLIED,
    ).select_related('product').prefetch_related(
        Prefetch(
            'cart_inventory',
            queryset=models.RequestInventory.objects.select_related('location__rack').order_by('pk'),
            to_attr='pick_locations',
        ),
        Prefetch(
            'location_inv',
            queryset=models.InventoryLocation.objects.filter(
                cellar=cellar, location__isnull=False,
            ).select_related('location__rack').order_by('pk'),
            to_attr='legacy_locations',
        ),
    ).order_by('last_actioned', 'pk')

    from_date = parse_date(request.GET.get('from', '').strip())
    to_date = parse_date(request.GET.get('to', '').strip())
    if from_date:
        inventory = inventory.filter(last_actioned__date__gte=from_date)
    if to_date:
        inventory = inventory.filter(last_actioned__date__lte=to_date)

    for bottle in inventory:
        pick_location = next((
            item.location for item in bottle.pick_locations
            if bottle.request_id and item.request_id == bottle.request_id and item.location_id
        ), None)
        if pick_location is None:
            pick_location = next((item.location for item in bottle.legacy_locations), None)
        writer.writerow([
            cellar.name,
            bottle.product.name,
            bottle.product.year,
            pick_location.rack.name if pick_location else '',
            bottle.last_actioned,
        ])

    return response

@login_required(login_url='/')
def StyleCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        #filename = f"%sProductExport.csv" % request.session.get('cellar_name')
        headers={"Content-Disposition": 'attachment; filename="StyleExport.csv"'},
    )
    header=[]
    for f in models.Style._meta.fields:
        if models.Style._meta.get_field(f.name).related_model:
            header.append(f'%s_id' % f.name)
        else:
            header.append(f.name)

    writer = csv.writer(response)
    writer.writerow(header)
    qs = models.Style.objects.filter(cellar_id=request.session.get('cellar')).values_list()
    for r in qs:
        writer.writerow(r)

    return response

@login_required(login_url='/')
def StyleCSVUpload(request):

    if request.method == 'POST':
        csv_file = request.FILES['myfile']
        decoded_file = csv_file.read().decode('utf-8').splitlines()
        reader = csv.DictReader(decoded_file)
        # Process the CSV data here
        for row in reader:
            #update_or_create data.
            #force the cellar to the current selected cellar
            obj, created = models.Style.objects.update_or_create(
                cellar_id=request.session.get('cellar'),
                name = row['name'], 
                year = row['year'],
                defaults = {
                    'name': row['name'],
                    'description': row['description'],
                    'colour': row['colour'],
                },
                )

        return redirect(reverse('cellar:style-list'))

    return render(request, 'cellar/import.html')    

@login_required(login_url='/')
def RegionCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        #filename = f"%sProductExport.csv" % request.session.get('cellar_name')
        headers={"Content-Disposition": 'attachment; filename="RegionExport.csv"'},
    )
    header=[]
    for f in models.Region._meta.fields:
        if models.Region._meta.get_field(f.name).related_model:
            header.append(f'%s_id' % f.name)
        else:
            header.append(f.name)

    writer = csv.writer(response)
    writer.writerow(header)
    qs = models.Region.objects.filter(cellar_id=request.session.get('cellar')).values_list()
    for r in qs:
        writer.writerow(r)

    return response

@login_required(login_url='/')
def RegionCSVUpload(request):

    if request.method == 'POST':
        csv_file = request.FILES['myfile']
        decoded_file = csv_file.read().decode('utf-8').splitlines()
        reader = csv.DictReader(decoded_file)
        # Process the CSV data here
        for row in reader:
            #update_or_create data.
            #force the cellar to the current selected cellar
            obj, created = models.Region.objects.update_or_create(
                cellar_id=request.session.get('cellar'),
                name = row['name'], 
                defaults = {
                    'name': row['name'],
                },
                )

        return redirect(reverse('cellar:region-list'))

    return render(request, 'cellar/import.html') 

@login_required(login_url='/')
def csrCSVExport(request):
    # Create the HttpResponse object with the appropriate CSV header.
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="CountryStateRegion.csv"'},
    )
    header=[]
    for f in models.CountryStateRegion._meta.fields:
        if models.CountryStateRegion._meta.get_field(f.name).related_model:
            header.append(f'%s_id' % f.name)
        else:
            header.append(f.name)

    writer = csv.writer(response)
    writer.writerow(header)
    qs = models.CountryStateRegion.objects.filter(cellar_id=request.session.get('cellar')).values_list()
    for r in qs:
        writer.writerow(r)

    return response

@login_required(login_url='/')
def csrCSVUpload(request):

    if request.method == 'POST':
        csv_file = request.FILES['myfile']
        decoded_file = csv_file.read().decode('utf-8').splitlines()
        reader = csv.DictReader(decoded_file)
        # Process the CSV data here
        for row in reader:
            #update_or_create data.
            #force the cellar to the current selected cellar
            obj, created = models.CountryStateRegion.objects.update_or_create(
                cellar_id=request.session.get('cellar'),
                country = row['country'],
                state = row['state'],
                region = row['region'],
                defaults = {
                    'country': row['country'],
                    'state': row['state'],
                    'region': row['region'],
                },
                )

        return redirect(reverse('cellar:csr-list'))

    return render(request, 'cellar/import.html') 

@login_required(login_url='/')
@require_POST
@transaction.atomic
def InventoryReserveView(request, pk):
    if not has_access2(app_name, 'product-list', request.user):
        return JsonResponse({'status': 'ERROR', 'message': 'Access denied.'}, status=403)
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return HttpResponseBadRequest('Invalid request')
    try:
        payload = json.load(request).get('payload', {})
        slot = int(payload.get('slot', 1))
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'status': 'ERROR', 'message': 'Invalid bottle position.'}, status=400)
    if slot not in (1, 2):
        return JsonResponse({'status': 'ERROR', 'message': 'Invalid bottle position.'}, status=400)

    cellar = get_object_or_404(
        models.Cellar.objects.filter(
            cellaruser_cellar__user=request.user,
            cellaruser_cellar__active=True,
        ),
        pk=request.session.get('cellar'),
    )
    location = get_object_or_404(
        models.Location.objects.select_for_update().select_related('rack'),
        pk=pk,
        rack__active=True,
    )
    inventory = location.inventory if slot == 1 else location.inventory2
    if inventory is None:
        return JsonResponse({'status': 'ERROR', 'message': 'This bottle position is empty.'}, status=404)
    if inventory.cellar_id != cellar.pk or location.rack.cellar_id != cellar.pk:
        return JsonResponse({'status': 'ERROR', 'message': 'This bottle is not in the active cellar.'}, status=403)
    if inventory.status != models.Inventory.INSTOCK or inventory.request_id is not None:
        return JsonResponse(
            {'status': 'ERROR', 'message': 'This bottle is no longer available.'},
            status=409,
        )

    pick_list = models.Request.objects.filter(
        cellar=cellar,
        active=True,
        inventory_request__status=models.Inventory.RESERVED,
    ).distinct().order_by('pk').first()
    if pick_list is None:
        pick_list = models.Request.objects.create(cellar=cellar, active=True)

    try:
        inventory = reserve_bottle(inventory, location, pick_list, request.user)
    except InventoryTransitionError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=409)
    return JsonResponse({
        'status': 'OK',
        'request_id': pick_list.pk,
        'product': inventory.product_id,
        'slot': slot,
    })


@login_required(login_url='/')
def AJAXCellInfo(request, pk):
    if request.method != 'POST' or request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return HttpResponseBadRequest('Invalid request')

    location = get_object_or_404(
        models.Location.objects.select_related(
            'inventory__product__style',
            'inventory__product__csr',
            'inventory__cellar',
            'inventory2__product__style',
            'inventory2__product__csr',
            'inventory2__cellar',
        ),
        pk=pk,
    )
    inventories = [(slot, item) for slot, item in enumerate(location.inventories, start=1) if item]
    if not inventories:
        return JsonResponse({'detail': 'This rack cell is empty.'}, status=404)

    items = []
    for slot, inventory in inventories:
        product = inventory.product
        cellar_id = inventory.cellar_id or product.cellar_id
        inventory_queryset = models.Inventory.objects.filter(product=product)
        if cellar_id is not None:
            inventory_queryset = inventory_queryset.filter(cellar_id=cellar_id)

        country = product.csr.country if product.csr else ''
        state = product.csr.state if product.csr else ''
        region = product.csr.region if product.csr else ''
        label_images = list(product.label_images.select_related().order_by('side').values('pk', 'side'))
        items.append({
            'slot': slot,
            'name': product.name,
            'year': product.year,
            'barcode': product.barcode,
            'bottle_volume_ml': product.bottle_volume_ml,
            'style': product.style.name if product.style else '',
            'country': country,
            'vinyard': product.vinyard,
            'url': product.producer_url or '',
            'state': state,
            'region': region,
            'current_value': str(product.current_value) if product.current_value is not None else '',
            'cellaring_notes': product.cellaring_notes,
            'sensory_notes': product.sensory_notes,
            'serving_notes': product.serving_notes,
            'ratings_notes': product.ratings_notes,
            'pricing_notes': product.pricing_notes,
            'reserved': inventory.get_status_display(),
            'instock': inventory_queryset.filter(status=models.Inventory.INSTOCK).count(),
            'product_pk': product.pk,
            'label_images': [
                {
                    'pk': image['pk'],
                    'side': image['side'],
                    'label': dict(models.ProductLabelImage.SIDE_CHOICES).get(image['side'], image['side']),
                    'url': reverse('cellar:product-label-image', args=[image['pk']]),
                }
                for image in label_images
            ],
        })

    return JsonResponse({**items[0], 'items': items, 'row': location.row, 'column': location.column})

@login_required(login_url='/')
def AJAXToggleConfig(request, pk):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if is_ajax:
        loc = get_object_or_404(models.Location, pk=pk)
        active = not loc.active
        loc.active = active
        loc.save()
        return JsonResponse({'status': active})
    else:
        return HttpResponseBadRequest('Invalid request')

@login_required(login_url='/')
@transaction.atomic
def AJAXTogglePick(request, pk):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not is_ajax or request.method != 'POST':
        return HttpResponseBadRequest('Invalid request')
    try:
        payload = json.load(request).get('payload', {})
        slot = int(payload.get('slot', 1))
        expected_request_value = payload.get('request')
        expected_request_id = int(expected_request_value) if expected_request_value is not None else None
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'status': 'ERROR', 'message': 'Invalid pick request.'}, status=400)
    if slot not in (1, 2):
        return HttpResponseBadRequest('Invalid rack slot')

    location = get_object_or_404(models.Location.objects.select_for_update(), pk=pk)
    inventory_field = 'inventory' if slot == 1 else 'inventory2'
    inventory = getattr(location, inventory_field)
    if expected_request_id is None:
        if inventory is None or inventory.status != models.Inventory.INSTOCK or inventory.request_id is not None:
            return JsonResponse({
                'status': 'ERROR',
                'message': 'This bottle is no longer available to pick.',
            }, status=409)
        pick_request = models.Request.objects.create(cellar=inventory.cellar or location.rack.cellar)
        inventory.request = pick_request
        models.RequestInventory.objects.create(request=pick_request, location=location, inventory=inventory)
    else:
        if (
            inventory is None
            or inventory.status != models.Inventory.RESERVED
            or inventory.request_id != expected_request_id
        ):
            active_request = models.Request.objects.filter(
                cellar_id=request.session.get('cellar'),
                active=True,
                inventory_request__status=models.Inventory.RESERVED,
            ).distinct().order_by('pk').first()
            return JsonResponse({
                'status': 'STALE',
                'code': 'STALE_PICK_LIST',
                'message': 'This bottle was already actioned on another device. The pick view has been refreshed.',
                'redirect_url': reverse('cellar:request-pick') if active_request else reverse('cellar:request-list'),
            }, status=409)
        pick_request = get_object_or_404(
            models.Request,
            pk=expected_request_id,
            cellar_id=request.session.get('cellar'),
        )

    user_obj = request.user
    cellar = inventory.cellar or location.rack.cellar

    try:
        inventory = supply_bottle(inventory, location, slot, pick_request, user_obj)
    except InventoryTransitionError as exc:
        return JsonResponse({'status': 'ERROR', 'message': str(exc)}, status=409)
    close_pick_list_if_complete(pick_request)

    reserved_count = models.Inventory.objects.filter(cellar=cellar, status=models.Inventory.RESERVED).count()
    return JsonResponse({'status': 'OK', 'badgereserved': reserved_count})

@login_required(login_url='/')
@transaction.atomic
def AJAXToggleRack(request, pk):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if request.method != 'POST' or not is_ajax:
        return HttpResponseBadRequest('Invalid request')

    data = json.load(request)
    payload = data.get('payload')
    product_pk = payload['product_pk']
    slot = payload.get('slot', 1)
    if slot not in (1, 2):
        return HttpResponseBadRequest('Invalid rack slot')
    action = payload.get('action')
    if action not in (None, 'allocate', 'unrack'):
        return HttpResponseBadRequest('Invalid rack action')

    product = get_object_or_404(models.Product, pk=product_pk)
    p_name = product.name
    p_year = product.year
    p_color = product.style.colour

    loc = get_object_or_404(models.Location.objects.select_for_update(), pk=pk)
    if slot > loc.capacity:
        return HttpResponseBadRequest('Slot exceeds cell capacity')
    cellar = loc.rack.cellar or product.cellar
    inventory_field = 'inventory' if slot == 1 else 'inventory2'
    current_inventory = getattr(loc, inventory_field)

    if current_inventory is not None:
        if action == 'allocate':
            return JsonResponse({'status': 'OCCUPIED'})
        if current_inventory.product_id != product.pk:
            return JsonResponse({'status': 'OCCUPIED'})
        if current_inventory.status != models.Inventory.INSTOCK:
            return JsonResponse({'status': 'OCCUPIED'})
        current_inventory.status = models.Inventory.UNRACKED
        current_inventory.save(update_fields=['status'])
        setattr(loc, inventory_field, None)
        loc.save(update_fields=[inventory_field])
        models.InventoryLocation.objects.filter(inventory=current_inventory).delete()
    else:
        if action == 'unrack':
            return JsonResponse({'status': 'EMPTY'})
        unracked_inventory = models.Inventory.objects.filter(
            cellar=cellar,
            product=product,
            status=models.Inventory.UNRACKED,
        ).exclude(
            Q(location_inventory__isnull=False)
            | Q(location_inventory2__isnull=False)
        ).first()
        if unracked_inventory is None:
            return JsonResponse({'status': 'NA'})
        unracked_inventory.status = models.Inventory.INSTOCK
        unracked_inventory.save(update_fields=['status'])
        setattr(loc, inventory_field, unracked_inventory)
        loc.save(update_fields=[inventory_field])
        models.InventoryLocation.objects.get_or_create(
            cellar=cellar,
            inventory=unracked_inventory,
            location=loc,
        )

    badgeunracked = models.Inventory.objects.values('product').filter(
        status=models.Inventory.UNRACKED,
    ).distinct().count()
    unracked = models.Inventory.objects.filter(
        cellar=cellar,
        product=product,
        status=models.Inventory.UNRACKED,
    ).count()
    return JsonResponse({
        'status': 'OK',
        'unracked': unracked,
        'badgeunracked': badgeunracked,
        'name': p_name,
        'year': p_year,
        'color': p_color,
        'slot': slot,
    })

@login_required(login_url='/')
def AJAXCart(request):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if is_ajax:
        return JsonResponse({'cart': request.session.get('cart',[])})
    else:
        return HttpResponseBadRequest('Invalid request')
