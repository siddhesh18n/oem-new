from django.db import migrations
from django.db.models import Q


PARCEL_DEFAULTS = {
    'variant_meta_weight': '500',
    'variant_meta_length': '36',
    'variant_meta_height': '12.5',
    'variant_meta_breadth': '25',
}


def backfill_parcel_metadata(apps, schema_editor):
    Product = apps.get_model('store', 'Product')
    for field_name, value in PARCEL_DEFAULTS.items():
        blank = Q(**{field_name: ''}) | Q(**{f'{field_name}__isnull': True})
        Product.objects.filter(blank).update(**{field_name: value})


def clear_backfilled_parcel_metadata(apps, schema_editor):
    Product = apps.get_model('store', 'Product')
    for field_name, value in PARCEL_DEFAULTS.items():
        Product.objects.filter(**{field_name: value}).update(**{field_name: ''})


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0039_alter_product_variant_meta_breadth_and_more'),
    ]

    operations = [
        migrations.RunPython(
            backfill_parcel_metadata,
            clear_backfilled_parcel_metadata,
        ),
    ]
