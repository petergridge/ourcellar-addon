from django.db import migrations


def remove_variety_functions(apps, schema_editor):
    database = schema_editor.connection.alias
    function_model = apps.get_model('help', 'Function')
    role_model = apps.get_model('help', 'Role')
    role_function_model = apps.get_model('help', 'RoleFunction')
    menu_item_model = apps.get_model('help', 'MenuItem')
    names = ('variety-list', 'variety-add', 'variety-update', 'variety-delete', 'variety-import', 'variety-export')
    functions = function_model.objects.using(database).filter(
        namespace='cellar',
        name__in=names + tuple('cellar:' + name for name in names),
    )
    role_model.objects.using(database).filter(home__in=functions).update(home=None)
    menu_item_model.objects.using(database).filter(function__in=functions).delete()
    role_function_model.objects.using(database).filter(function__in=functions).delete()
    functions.delete()


class Migration(migrations.Migration):
    dependencies = [
        ('cellar', '0003_seed_wine_regions'),
        ('help', '0003_alter_menuitem_parent'),
    ]

    operations = [
        migrations.RunPython(remove_variety_functions, migrations.RunPython.noop),
        migrations.RemoveField(model_name='product', name='variety'),
        migrations.DeleteModel(name='Variety'),
    ]