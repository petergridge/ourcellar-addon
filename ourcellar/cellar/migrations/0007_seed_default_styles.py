import csv
from pathlib import Path

from django.db import migrations


def seed_default_styles(apps, schema_editor):
    style_model = apps.get_model('cellar', 'Style')
    styles = style_model.objects.using(schema_editor.connection.alias)
    fixture = Path(__file__).resolve().parent.parent / 'fixtures' / 'default_styles.csv'
    with fixture.open(encoding='utf-8-sig', newline='') as source:
        for row in csv.DictReader(source):
            name = row['name'].strip()
            if not styles.filter(name__iexact=name).exists():
                styles.create(name=name, description=row['description'], colour=row['colour'])


class Migration(migrations.Migration):
    dependencies = [('cellar', '0006_request_pick_list')]

    operations = [migrations.RunPython(seed_default_styles, migrations.RunPython.noop)]