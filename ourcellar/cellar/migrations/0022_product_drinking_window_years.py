import re
import django.core.validators
from django.db import migrations, models


def populate_drinking_window_years(apps, schema_editor):
    Product = apps.get_model('cellar', 'Product')
    pattern = re.compile(r'^\s*(\d{4})(?:\s*(?:-|\u2013|\u2014|to)\s*(\d{4}))?\s*$', re.IGNORECASE)
    for product in Product.objects.exclude(drinking_window='').iterator():
        match = pattern.fullmatch(product.drinking_window or '')
        if not match:
            continue
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start <= end:
            product.drinking_window_start = start
            product.drinking_window_end = end
            product.save(update_fields=['drinking_window_start', 'drinking_window_end'])


def clear_drinking_window_years(apps, schema_editor):
    Product = apps.get_model('cellar', 'Product')
    Product.objects.update(drinking_window_start=None, drinking_window_end=None)


class Migration(migrations.Migration):

    dependencies = [
        ('cellar', '0021_product_barcode'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='drinking_window_start',
            field=models.PositiveIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1000), django.core.validators.MaxValueValidator(9999)]),
        ),
        migrations.AddField(
            model_name='product',
            name='drinking_window_end',
            field=models.PositiveIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1000), django.core.validators.MaxValueValidator(9999)]),
        ),
        migrations.RunPython(populate_drinking_window_years, clear_drinking_window_years),
    ]
