from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('cellar', '0022_product_drinking_window_years'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='product',
            name='drinking_window',
        ),
    ]
