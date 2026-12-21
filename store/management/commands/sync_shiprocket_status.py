import logging
from django.core.management.base import BaseCommand
from store.models import Order
from store.services.shiprocket import sync_tracking_status

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Sync Shiprocket tracking status for all active orders'

    def handle(self, *args, **options):
        orders = Order.objects.filter(
            shipping_status__in=['shipment_created', 'picked_up', 'in_transit', 'out_for_delivery'],
        ).exclude(shipment_id='', awb_code='')

        updated = 0
        failed = 0
        for order in orders:
            try:
                result = sync_tracking_status(order)
                if result:
                    updated += 1
                    self.stdout.write(f'Synced {order.order_number}: {order.shipping_status}')
                else:
                    failed += 1
            except Exception as e:
                failed += 1
                logger.error('Sync failed for %s: %s', order.order_number, str(e))

        self.stdout.write(self.style.SUCCESS(
            f'Sync complete: {updated} updated, {failed} failed out of {orders.count()}'
        ))
