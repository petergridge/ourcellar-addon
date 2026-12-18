from django.contrib import admin
from import_export.admin import ImportExportModelAdmin,ExportActionMixin

class CellarAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display= [ 
        'name',
        'description',
        'cellar_group',
        'owner',
    ]
    search_fields= [ 
        'name',
        'description',
        'cellar_group',
        'owner',
    ]

class CellarUserAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display= [ 
        'cellar',
        'user',
        'role',
    ]
    search_fields= [ 
        'cellar',
        'user',
        'role',
    ]

class RackAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display= [ 
        'cellar',
        'name',
        'description',
        'active',
    ]
    search_fields= [ 
        'cellar',
        'name',
        'description',
        'active',
    ]

class CountryStateRegionAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display= [ 
        'country',
        'state',
        'region',
        'cellar',
    ]
    search_fields= [ 
        'country',
        'state',
        'region',
        'cellar',
    ]


class ProductAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[ 
        'id',
        'name',
        'year',
        'style',
        'vinyard',
        'csr',
        'current_value',
        'producer_url', ]
   
    search_fields=[
        'name',
        'year',
        'style',
        'vinyard',
        'csr',
        'current_value', ]

class PurchaseAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[ 
        'id',
        'cellar',
        'product', 
        'purchase_price', 
        'purchased_by', 
        'purchased_on', 
        'volume',]
    search_fields=[ 
        'cellar',
        'product', 
        'purchased_by', 
        'purchased_on', 
        'volume',]
    
class InventoryAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[ 
        'id',
        'cellar',
        'product',
        'status',
        'purchase',
        'request',
        'last_actioned',
        'last_actioned_by',
    ]
    
class RequestAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[
        'id',
        'cellar',
        'requested_on',
        'required_on',
    ]

class LocationAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[
        'id',
        'rack',
        'row',
        'column',
        'active',
    ]

class RequestInventoryAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display= [ 
        'request',
        'location',
        'inventory',
    ]

class StyleAdmin(ImportExportModelAdmin, ExportActionMixin):
    list_display=[
        'id',
        'name',
        'description',
        'colour',
        'cellar',
    ]

#Register your models here.
from .models import Cellar
from .models import CellarUser
from .models import Rack
from .models import Location
from .models import Product
from .models import Purchase
from .models import Request
from .models import Inventory
from .models import Style
from .models import RequestInventory
from .models import CountryStateRegion


admin.site.register(Cellar,CellarAdmin)
admin.site.register(CellarUser,CellarUserAdmin)
admin.site.register(Rack,RackAdmin)
admin.site.register(Location,LocationAdmin)
admin.site.register(Purchase,PurchaseAdmin)
admin.site.register(Request,RequestAdmin)
admin.site.register(Inventory,InventoryAdmin)
admin.site.register(Style,StyleAdmin)
admin.site.register(RequestInventory,RequestInventoryAdmin)
admin.site.register(Product,ProductAdmin)
admin.site.register(CountryStateRegion,CountryStateRegionAdmin)
