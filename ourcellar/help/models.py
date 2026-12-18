from django.db import models
from markdownx.models import MarkdownxField
from django.contrib.auth.models import User
# Implementation of Optimistic locking
from optimistic_lock import VersionField, VersionedMixin


#help_ref: the value used to link the help
class HelpPage(VersionedMixin, models.Model):
    help_ref = models.CharField(max_length=100, unique=False, verbose_name='reference id')
    namespace = models.CharField(max_length=30, unique=False, blank=True, null=True,verbose_name='Application',help_text='Namespace of the application')
    help_text = MarkdownxField(verbose_name=' ')
    version = VersionField()
    class Meta:
         unique_together = ["namespace", "help_ref"]
    def __str__(self):
            return f'{self.namespace}:{self.help_ref}'

# menu definition
class Menu(models.Model):
    name = models.CharField(max_length=30, unique=True, help_text='menu name')
    description = models.CharField(max_length=100, blank=True, null=True)
    brand = models.CharField(max_length=30, blank=True, null=True, help_text='Navbar branding text')
    brand_target = models.CharField(max_length=50, default='#', help_text='Navbar branding hyperlink target')
    def __str__(self):
            return self.name

# items associated to a menu
# only items associated with the menu's role are valid
class MenuItem(models.Model):
    menu = models.ForeignKey('Menu', on_delete=models.CASCADE,related_name='menuitem_menu')
    function = models.ForeignKey('Function', on_delete=models.CASCADE, blank=True, null=True,related_name='menuitem_function'
                                 ,limit_choices_to={'menu_candidate':True})
    name = models.CharField(max_length=100, help_text='item name')
    parent = models.ForeignKey('MenuItem', blank=True, null=True, on_delete=models.CASCADE,limit_choices_to={'function__id':None})
    order = models.IntegerField()
    def __str__(self):
            return self.name
    class Meta:
         unique_together = ["menu", "function", "name", "parent"]

#  validate a users access
#  create selection list for menu items
class Function(models.Model):
    name = models.CharField(max_length=100, unique=False, help_text='function name')
    namespace = models.CharField(max_length=30, unique=False,verbose_name='Application',help_text='Namespace of the application')
    target = models.CharField(max_length=50, default='#')
    alt_target = models.CharField(max_length=50, blank=True, null=True, help_text='Alternate target when a user does not have access')
    description = models.CharField(max_length=100, blank=True, null=True)
    menu_candidate = models.BooleanField(default=False)
    search = models.BooleanField(default=False)
    class Meta:
        unique_together = ("namespace", "name",)
    def __str__(self):
        return f'{self.namespace}:{self.name}'

# definition of roles that limit user access
# could use django group instead
class Role(models.Model):
    name = models.CharField(max_length=30, unique=False, help_text='role name')
    namespace = models.CharField(max_length=30, blank=True, null=True, unique=False)
    description = models.CharField(max_length=100, blank=True, null=True)
    menu = models.ForeignKey('Menu', on_delete=models.CASCADE, blank=True, null=True, related_name='menu')
    home = models.ForeignKey('Function', on_delete=models.CASCADE, blank=True, null=True, related_name='role_menu'
                                 ,limit_choices_to={'menu_candidate':True})
    extends_role = models.ManyToManyField("self", related_name='extendsrole', symmetrical=False, blank=True, through='ExtendRole')
    role_functions = models.ManyToManyField(
        Function,
        through="RoleFunction",
        through_fields=("role", "function"),
        related_name='rolefunctions'
    )    
    user_roles = models.ManyToManyField(
        User,
        through="UserRole",
        through_fields=("role", "user"),
        related_name='userroles'
    )
    class Meta:
        unique_together = ("namespace", "name",)

    def __str__(self):
        return self.name

# role includes the functions of extends
class ExtendRole(models.Model):
    role = models.ForeignKey('Role', on_delete=models.DO_NOTHING, blank=True, null=True, related_name='role', help_text='Inherits funtionality from Extends')
    extends = models.ForeignKey('Role', on_delete=models.DO_NOTHING, blank=True, null=True, related_name='extends', help_text='')
    class Meta:
        unique_together = ("role", "extends")

# functions a role has allocated
class RoleFunction(models.Model):
    role = models.ForeignKey('Role', on_delete=models.DO_NOTHING, blank=True, null=True, related_name='role_function')
    function = models.ForeignKey('Function', on_delete=models.DO_NOTHING, blank=True, null=True, related_name='functions')
    class Meta:
        unique_together = ("role", "function")

# roles a user has allocated
class UserRole(models.Model):
    role = models.ForeignKey('Role', on_delete=models.DO_NOTHING, blank=True, null=True, related_name='user_role')
    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, blank=True, null=True, related_name='role_user')
    active = models.BooleanField(default=False)
  