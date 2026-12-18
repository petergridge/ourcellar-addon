from django.contrib import admin
from . import models

class MenuAdmin(admin.ModelAdmin):
    list_display = ('name','description','brand','brand_target')

class MenuItemAdmin(admin.ModelAdmin):
    list_display = ('menu','function','name','parent','order')

class FunctionAdmin(admin.ModelAdmin):
    list_display = ('namespace','name','target','alt_target','description','menu_candidate','search')

class RoleAdmin(admin.ModelAdmin):
    list_display = ('namespace','name','description','menu','home')

class ExtendRoleAdmin(admin.ModelAdmin):
    list_display = ('role','extends')

class RoleFunctionAdmin(admin.ModelAdmin):
    list_display = ('role','function')

class UserRoleAdmin(admin.ModelAdmin):
    list_display = ('role','user')

# Register your models here.
admin.site.register(models.HelpPage)
admin.site.register(models.Menu, MenuAdmin)
admin.site.register(models.MenuItem, MenuItemAdmin)
admin.site.register(models.Function, FunctionAdmin)
admin.site.register(models.Role, RoleAdmin)
admin.site.register(models.ExtendRole, ExtendRoleAdmin)
admin.site.register(models.RoleFunction, RoleFunctionAdmin)
admin.site.register(models.UserRole, UserRoleAdmin)

