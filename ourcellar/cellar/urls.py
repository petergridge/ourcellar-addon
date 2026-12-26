"""
URL configuration for cellar_project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path, re_path as url
from cellar import views

admin.site.site_header = "HA Cellar Admin"
admin.site.site_title  = "HA Cellar Admin"
admin.site.index_title = "HA Cellar Administration"

app_name = 'cellar'
 
urlpatterns = [
    path('', views.RackInventoryView, name="home"),
    path('r', views.RackInventoryView, name="home"),
 
    url(r'^cellar/list/$', views.CellarListView.as_view(), name="cellar-list" ),
    url(r'^cellar/add/$', views.CellarCreateView.as_view(), name="cellar-add" ),
    url(r'^cellar/(?P<pk>[0-9]+)/$', views.CellarUpdateView.as_view(), name="cellar-update" ),
    url(r'^cellar/set/(?P<pk>[0-9]+)/$', views.CellarSet.as_view(), name="cellar-set" ),

    url(r'^cellaruser/list/$', views.CellarUserListView.as_view(), name="cellaruser-list" ),
    url(r'^cellaruser/add/$', views.CellarUserAdd.as_view(), name="cellaruser-add" ),
    url(r'^cellaruser/(?P<pk>[0-9]+)/$', views.CellarUserUpdateView.as_view(), name="cellaruser-update" ),
    url(r'^cellaruser/revoke/(?P<pk>[0-9]+)$', views.CellarUserRevokeView.as_view(), name="cellaruser-revoke" ),

    url(r'^product/list/$', views.ProductFilterExListView.as_view(), name="product-list" ),
    url(r'^product/list/archived$', views.ProductFilterExListView.as_view(), name="product-list-archived" ),
    url(r'^product/add/$', views.ProductCreateView.as_view(), name="product-add" ),
    url(r'^product/analyze-label/$', views.ProductLabelAnalyzeView, name="product-label-analyze" ),
    url(r'^product/find-wine-details/$', views.ProductWineResearchView, name="product-wine-research" ),
    url(r'^product/find-wine-details/$', views.ProductWineResearchView, name="product-wine-research" ),
    url(r'^product/label-image/(?P<pk>[0-9]+)/$', views.ProductLabelImageView, name="product-label-image" ),
    url(r'^product/(?P<pk>[0-9]+)/use-unracked/$', views.ProductUseUnrackedView, name="product-use-unracked" ),
    url(r'^product/(?P<pk>[0-9]+)/$', views.ProductUpdateView.as_view(), name="product-update" ),
    url(r'^product/restore/(?P<pk>[0-9]+)/$', views.ProductRestoreView.as_view(), name="product-restore" ),
    url(r'^product/delete/(?P<pk>[0-9]+)/$', views.ProductDeleteView.as_view(), name="product-delete" ),
    url(r'^product/copy/(?P<pk>[0-9]+)$', views.ProductCopyView.as_view(), name="product-copy" ),
    url(r'^product/export/$', views.ProductCSVExport, name='product-export'),
    url(r'^product/import/$', views.ProductCSVUpload, name='product-import'),

    url(r'^purchase/list/$', views.PurchaseFilterExListView.as_view(), name="purchase-list" ),
    url(r'^purchase/list/(?P<pk>[0-9]+)/$', views.PurchaseListView.as_view(), name="purchase-list" ),
    url(r'^purchase/add/(?P<pk>[0-9]+)/$', views.PurchaseCreateView.as_view(), name="purchase-add" ),
    url(r'^purchase/(?P<pk>[0-9]+)/$', views.PurchaseUpdateView.as_view(), name="purchse-update" ),
    url(r'^purchase/delete(?P<pk>[0-9]+)/$', views.PurchaseDeleteView.as_view(), name="purchase-delete" ),

    url(r'^request/list/reserved/$', views.RequestListView.as_view(), name="request-list-reserved" ),
    url(r'^request/list/all/$', views.RequestListView.as_view(), name="request-list-all" ),
    url(r'^request/list/(?P<requests>[-\w]+)/$', views.RequestListView.as_view(), name="request-list-filtered" ),
    url(r'^request/list/$', views.RequestListView.as_view(), name="request-list" ),
    url(r'^request/continue/$', views.RequestContinueView, name="request-continue" ),
    url(r'^request/(?P<pk>[0-9]+)/$', views.RequestUpdateView, name="request" ),
    url(r'^request/product/(?P<pk>[0-9]+)/$', views.RequestProductView, name="request-update" ),
    url(r'^request/return/(?P<pk>[0-9]+)/$', views.RequestInventoryReturnView, name="request-return" ),
    url(r'^request/pick/(?P<request_pk>[0-9]+)/$', views.RackPick.as_view(), name="request-pick" ),
    url(r'^request/pick/$', views.RackPick.as_view(), name="request-pick" ),
    url(r'^request/modal/$', views.AJAXCart, name="request-cart" ),

    url(r'^rack/list/$', views.RackListView.as_view(), name="rack-list" ),

    url(r'^rack/configure/$', views.RackConfigure.as_view(), name="rack-configure" ),
    url(r'^rack/configure/(?P<pk>[0-9]+)/$', views.RackConfigure.as_view(), name="rack-configure2" ),
    url(r'^rack/(?P<pk>[0-9]+)/wled/$', views.RackWLEDConfigureView, name="rack-wled-configure" ),
    url(r'^rack/(?P<pk>[0-9]+)/wled/sync/$', views.RackWLEDSyncView, name="rack-wled-sync" ),
    url(r'^rack/wled/highlight/$', views.RackWLEDHighlightView, name="rack-wled-highlight" ),
    url(r'^rack/delete/(?P<pk>[0-9]+)/$', views.RackDeleteView.as_view(), name="rack-delete" ),

    url(r'^rack/productview/(?P<product_pk>[0-9]+)/$', views.RackProduct.as_view(), name="rack-productview" ),
    url(r'^rack/add/$', views.RackCreateView.as_view(), name="rack-add" ),
    url(r'^rack/(?P<pk>[0-9]+)/$', views.RackUpdateView.as_view(), name="rack-update" ),
    url(r'^rack/set/(?P<pk>[0-9]+)/$', views.RackSet.as_view(), name="rack-set" ),

    url(r'^inventory/list/$', views.RackInventoryView, name="rack-inventoryview" ),
    url(r'^inventory/reserve/(?P<pk>[0-9]+)/$', views.InventoryReserveView, name="inventory-reserve" ),
    url(r'^inventory/stocktake/$', views.StocktakeCSVExport, name="rack-inventorystocktake" ),
    url(r'^inventory/insurance/$', views.InsuranceCSVExport, name="rack-inventoryinsurance" ),
    url(r'^inventory/used/$', views.UsageCSVExport, name="rack-inventoryused" ),

    url(r'^style/list/$', views.StyleListView.as_view(), name="style-list" ),
    url(r'^style/add/$', views.StyleCreateView.as_view(), name="style-add" ),
    url(r'^style/(?P<pk>[0-9]+)/$', views.StyleUpdateView.as_view(), name="style-update" ),
    url(r'^style/delete/(?P<pk>[0-9]+)/$', views.StyleDeleteView.as_view(), name="style-delete" ),
    url(r'^style/export/$', views.StyleCSVExport, name='style-export'),
    url(r'^style/import/$', views.StyleCSVUpload, name='style-import'),


    url(r'^csr/list/$', views.CSRFilterExListView.as_view(), name="csr-list" ),
    url(r'^csr/add/$', views.CSRCreateView.as_view(), name="csr-add" ),
    url(r'^csr/(?P<pk>[0-9]+)/$', views.CSRUpdateView.as_view(), name="csr-update" ),
    url(r'^csr/delete/(?P<pk>[0-9]+)/$', views.CSRDeleteView.as_view(), name="csr-delete" ),
    url(r'^csr/export/$', views.csrCSVExport, name='csr-export'),
    url(r'^csr/import/$', views.csrCSVUpload, name='csr-import'),


    url(r'^configuration/(?P<pk>[0-9]+)/$', views.AJAXToggleConfig, name="cell_toggle" ),
    url(r'^pick/(?P<pk>[0-9]+)/$', views.AJAXTogglePick, name="cell_pick" ),
    url(r'^rackproduct/(?P<pk>[0-9]+)/$', views.AJAXToggleRack, name="cell_rack" ),
    url(r'^info/(?P<pk>[0-9]+)/$', views.AJAXCellInfo, name="cell_info" ),

]
