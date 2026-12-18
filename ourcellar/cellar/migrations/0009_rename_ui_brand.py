from django.db import migrations


def rename_ui_brand(apps, schema_editor):
    menu_model = apps.get_model('help', 'Menu')
    menu_model.objects.using(schema_editor.connection.alias).filter(brand='OurCellar').update(brand='HA Cellar')


class Migration(migrations.Migration):
    dependencies = [
        ('cellar', '0008_location_capacity'),
        ('help', '0003_alter_menuitem_parent'),
    ]

    operations = [migrations.RunPython(rename_ui_brand, migrations.RunPython.noop)]