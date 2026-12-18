from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('cellar', '0005_repair_empty_racks')]

    operations = [migrations.RemoveField(model_name='request', name='requested_by')]