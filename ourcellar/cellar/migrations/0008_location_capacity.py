from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('cellar', '0007_seed_default_styles')]

    operations = [
        migrations.AddField(
            model_name='location',
            name='capacity',
            field=models.PositiveSmallIntegerField(choices=[(1, 'One bottle'), (2, 'Two bottles')], default=2),
        ),
        migrations.AddConstraint(
            model_name='location',
            constraint=models.CheckConstraint(condition=models.Q(capacity__in=(1, 2)), name='location_valid_capacity'),
        ),
        migrations.AddConstraint(
            model_name='location',
            constraint=models.CheckConstraint(condition=models.Q(capacity=2) | models.Q(inventory2__isnull=True), name='location_second_slot_within_capacity'),
        ),
    ]