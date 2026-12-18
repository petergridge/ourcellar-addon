from django.urls import path, re_path as url
from . import views

app_name = 'main'
urlpatterns = [
    # path('home/', views.home, name='home'),
    path('logout/', views.logout_view, name='logout'),
]
