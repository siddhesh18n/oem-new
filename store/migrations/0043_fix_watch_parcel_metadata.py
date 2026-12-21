"""Replace oversized parcel defaults and normalize catalog weights to grams.

The previous 36 x 25 x 12.5 cm fallback made Shiprocket bill a 500 g watch as
2.25 kg of volumetric weight (4.5 kg for two watches). Watch-box dimensions
keep the applied weight equal to the real dead weight.
"""

from decimal import Decimal, InvalidOperation

from django.db import migrations, models


OLD_DIMENSIONS = {
    'variant_meta_length': '36',
    'variant_meta_breadth': '25',
    'variant_meta_height': '12.5',
}
NEW_DIMENSIONS = {
    'variant_meta_length': '20',
    'variant_meta_breadth': '15',
    'variant_meta_height': '8',
}
KG_WEIGHT_THRESHOLD = Decimal('20')


def fix_parcel_metadata(apps, schema_editor):
    Product = apps.get_model('store', 'Product')
    for product in Product.objects.all().iterator():
        updates = {}

        if all(
            str(getattr(product, field) or '').strip() == value
            for field, value in OLD_DIMENSIONS.items()
        ):
            updates.update(NEW_DIMENSIONS)

        try:
            weight = Decimal(str(product.variant_meta_weight or '').strip())
        except (InvalidOperation, TypeError, ValueError):
            weight = None
        if weight is not None and weight.is_finite() and Decimal('0') < weight <= KG_WEIGHT_THRESHOLD:
            updates['variant_meta_weight'] = str(int(weight * Decimal('1000')))

        if updates:
            Product.objects.filter(pk=product.pk).update(**updates)


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0042_returnpartnerrate_returnrequest_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='product',
            name='variant_meta_breadth',
            field=models.CharField(blank=True, default='15', max_length=200),
        ),
        migrations.AlterField(
            model_name='product',
            name='variant_meta_height',
            field=models.CharField(blank=True, default='8', max_length=200),
        ),
        migrations.AlterField(
            model_name='product',
            name='variant_meta_length',
            field=models.CharField(blank=True, default='20', max_length=200),
        ),
        migrations.RunPython(fix_parcel_metadata, migrations.RunPython.noop),
    ]
