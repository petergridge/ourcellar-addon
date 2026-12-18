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
from django.urls import include, path
#from cellar import views
from main.views import root_landing
from help.views import custom_permission_denied_view
from help.utils import process_urls
#from help.views import build_role_for_namespace

admin.site.site_header = "WineKnow Admin"
admin.site.site_title  = "WineKnow Admin Portal"
admin.site.index_title = "Welcome to the WineKnow Admin Portal"

handler403 = custom_permission_denied_view

urlpatterns = [
    path('', root_landing, name='root'),
    path('admin/', admin.site.urls),
    path('main/', include(('main.urls','main'), namespace='main')),
    path("accounts/", include("django.contrib.auth.urls")),
    path("select2/", include("django_select2.urls")),
    path('markdownx/',include('markdownx.urls')),
    path("cellar/", include(("cellar.urls",'cellar'), namespace='cellar')),
    path('help/', include(('help.urls','help'), namespace='help')),
    # path('home', home, name="home"),
]

# process_urls('cellar.urls', 'cellar')
#build_role_for_namespace(namespace,role)