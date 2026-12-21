from django.db import migrations


def clear_stuck_backorder_allocations(apps, schema_editor):
    """Backorders must stay unassigned so they can be reallocated later."""
    Order = apps.get_model('store', 'Order')
    Order.objects.filter(
        is_backorder=True,
        assigned_store__isnull=False,
    ).update(assigned_store=None, allocated_at=None)


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0040_backfill_product_parcel_metadata'),
    ]

    operations = [
        migrations.RunPython(clear_stuck_backorder_allocations, migrations.RunPython.noop),
    ]
