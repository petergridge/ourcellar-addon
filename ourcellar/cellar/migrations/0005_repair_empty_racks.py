from django.db import migrations


def repair_empty_racks(apps, schema_editor):
    database = schema_editor.connection.alias
    rack_model = apps.get_model('cellar', 'Rack')
    location_model = apps.get_model('cellar', 'Location')
    locations = location_model.objects.using(database)
    rack_ids = rack_model.objects.using(database).exclude(
        pk__in=locations.values('rack_id')
    ).values_list('pk', flat=True)
    for rack_id in rack_ids.iterator():
        locations.get_or_create(rack_id=rack_id, row=1, column=1, defaults={'active': True})


class Migration(migrations.Migration):
    dependencies = [('cellar', '0004_remove_variety')]

    operations = [migrations.RunPython(repair_empty_racks, migrations.RunPython.noop)]