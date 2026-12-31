import cellar.models as models
from django.urls import reverse
from django.utils.html import format_html
# from django.urls import reverse_lazy, reverse,NoReverseMatch
import django_tables2 as tables

class CellarTable(tables.Table):
    name = tables.Column(linkify=True)

    select = tables.TemplateColumn(template_name="cellar/buttontooltip.html",
                                verbose_name='',
                                extra_context={"class": "btn btn-outline-primary btn-sm",
                                               "label": "Select",
                                               "url":'cellar-set'
                                                })
    class Meta:
        model  = models.Cellar
        fields = ('name', 'description', 'owner', 'cellar_group',)
        attrs  = {"class":"table table-striped"}

class CellarUserTable(tables.Table):
    user = tables.Column(linkify=True)
    detail = tables.TemplateColumn(template_name="cellar/buttontooltipuser.html",
                                    verbose_name='',
                                    extra_context={
                                                "url":'cellaruser-revoke',
                                                "tooltip":"Revoke user uccess",
                                                "label": "Revoke",
                                                "style": "btn btn-outline-danger btn-sm"})
    class Meta:
        model = models.CellarUser
        fields = ('user', 'role', )
        attrs = {"class":"table table-striped"}

class RackTable(tables.Table):
    name = tables.Column(linkify=True)
    bottle_capacity = tables.Column(verbose_name='Bottle capacity')
    configure = tables.TemplateColumn(template_name="cellar/buttontooltip.html",
                                verbose_name='',
                                extra_context={"p_class": "btn btn-outline-primary btn-sm",
                                               "text": "Configure",
                                               "url": 'rack-configure2'
                                                })
    delete = tables.TemplateColumn(template_name="cellar/buttontooltip.html",
                                verbose_name='',
                                extra_context={
                                    "url": "rack-delete",
                                    "text": "Archive",
                                    "p_class": "btn btn-outline-danger btn-sm",
                                    })

    class Meta:
        model = models.Rack
        fields = ('name', 'description', 'bottle_capacity')
        attrs = {"class":"table table-striped"}


class StyleTable(tables.Table):
    name = tables.Column(linkify=True)
    delete = tables.TemplateColumn(template_name="cellar/buttonstylearchive.html",
                                verbose_name='',
                                )

    colour = tables.Column(attrs={
        'td': {
            'style': lambda record: 'background-color: {}'.format(record.colour)
        }
    })
    class Meta:
        model = models.Style
        fields = ('name', 'description','colour' )
        attrs = {"class":"table table-striped"}


class CSRTable(tables.Table):
    region = tables.Column(linkify=True)
    delete = tables.TemplateColumn(template_name="cellar/buttontooltipdelete.html",
                                verbose_name='',
                                extra_context={"style": "btn btn-outline-danger btn-sm",
                                                "label": "Archive",
                                                "url": "csr-delete"})

    class Meta:
        model = models.CountryStateRegion
        fields = ('region','state','country' )
        sequence = ('region', 'state', 'country', 'delete')
        attrs = {"class":"table table-striped"}


class ProductTableShifter(tables.Table):
    name      = tables.Column(linkify=True)
    year      = tables.Column()
    vinyard   = tables.Column()
    csr       = tables.Column(verbose_name='Region')
    style     = tables.Column()
    drinking_window_start = tables.Column(verbose_name='Drinking window start')
    drinking_window_end = tables.Column(verbose_name='Drinking window end')
    instock   = tables.Column(verbose_name='In stock')
    unracked  = tables.Column()
    reserved  = tables.Column()
    #producer_url = tables.TemplateColumn('<a href="{{record.producer_url}}" target="_blank">{{record.producer_url}}</a>')

    actions = tables.TemplateColumn(template_name="cellar/buttonproduct.html",
                                verbose_name='',
                                attrs={"th": {"class": "product-actions-column"}, "td": {"class": "product-actions-column"}},
                                extra_context={"role":"Cellar_User"})
    

    class Meta:
        model  = models.Product
        fields = (
            'name', 'year', 'style', 'vinyard', 'csr', 'drinking_window_start', 'drinking_window_end', 'current_value',
            'instock', 'unracked', 'reserved', 'actions',
        )
        sequence = (
            'name', 'year', 'style', 'vinyard', 'csr', 'drinking_window_start', 'drinking_window_end', 'current_value',
            'instock', 'unracked', 'reserved', 'actions',
        )
        attrs = {"class":"table table-hover"}

class PurchaseTable(tables.Table):
    #name = tables.Column(linkify=True)
    purchased_on = tables.DateTimeColumn(format ='d M Y',linkify=True)
    # delete = tables.TemplateColumn(template_name="cellar/buttontooltipdelete.html",
    #                         verbose_name='',
    #                         extra_context={"style": "btn btn-outline-danger btn-sm",
    #                                         "role": "Cellar_Admin",
    #                                         "url": "purchase-delete"})
    #purchased_on = tables.DateTimeColumn(format ='d M Y')
    class Meta:
        model  = models.Purchase
        fields = ('purchased_on', 'product', 'purchase_price', 'purchased_by', 'volume' )
        attrs = {"class":"table table-striped"}

class RequestTable(tables.Table):

    id = tables.Column(verbose_name='Pick list')
    detail = tables.TemplateColumn(template_name="cellar/buttontooltip.html",
                                verbose_name='',
                                extra_context={ "text": "Details",
                                                "p_class": "btn btn-outline-primary btn-sm",
                                                "url": 'request'})
    requested_on = tables.DateTimeColumn(format ='d M Y')   
    class Meta:
        model  = models.Request
        fields = ('detail','id','requested_on','supplied','declined','reserved','returned')
        attrs  = {"class":"table table-striped"}

class RequestdetailTable(tables.Table):

    id = tables.Column(verbose_name='Pick list')
    pick = tables.TemplateColumn(template_name="cellar/buttonpick.html",
                                verbose_name='',
                                extra_context={"url":'request-pick',
                                                "tooltip":"Show rack view",
                                                "label": "Show in rack view",
                                                "role": "Cellar_Admin"})
    requested_on = tables.DateTimeColumn(format ='d M Y, h:i A')

    class Meta:
        model  = models.Request
        fields = ('id','requested_on','pick')
        attrs  = {"class":"table table-striped"}


class RequestInventoryTable(tables.Table):

    action = tables.TemplateColumn(template_name="cellar/buttonrequestinventory.html",
                                   verbose_name='',
                                   extra_context={"role": "Cellar_User"})
    product = tables.Column(accessor="inventory__product")
    status  = tables.Column(accessor="inventory__status")
    rack    = tables.Column(accessor="location__rack", empty_values=())
    row     = tables.Column(accessor="location__row")
    column  = tables.Column(accessor="location__column")
    position = tables.Column(empty_values=(), verbose_name="Bottle position")
    #row = tables.Column(accessor="row")
    class Meta:
        #fields= ('product','rack','row','column','status','actioned_by','action','supply')
        sequence = ('product','rack','row','column','position','status','action')
        attrs    = {"class":"table table-striped"}

    def render_rack(self, record):
        if not record.location_id or not record.request_id:
            return '-'
        return format_html('<a href="{}?rack={}">{}</a>',
            reverse('cellar:request-pick', kwargs={'request_pk': record.request_id}),
            record.location.rack_id, record.location.rack)

    def render_position(self, record):
        if record.location_id:
            if record.location.inventory_id == record.inventory_id:
                return "Position 1"
            if record.location.inventory2_id == record.inventory_id:
                return "Position 2"
        return "-"

class StocktakeTable(tables.Table):

    class Meta:
        fields= ('product','rack','row','column','status','actioned_by','action','supply')
        sequence = ('product','rack','row','column','status','actioned_by','action','supply')
        attrs    = {"class":"table table-striped"}

