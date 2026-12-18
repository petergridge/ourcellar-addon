from django.urls import path, re_path as url
from . import views

app_name = 'help'
urlpatterns = [
    path('list/', views.PageListView.as_view(), name='home'),
    path('list/', views.PageListView.as_view(), name='help_list'),
    path('view/<str:function>/', views.markdown_content_view, name='help_show'),
    path('create/', views.PageCreateView.as_view(), name='help_create'),
    url(r'^update/(?P<pk>[0-9]+)/', views.PageUpdateView.as_view(), name='help_update'),
    url(r'^role/(?P<pk>[0-9]+)/', views.change_role, name='change_role'),
 ]


