"""Periodically reconcile pending Cashfree refunds for cancelled orders."""

import logging

from django.core.management.base import BaseCommand
from django.db import transaction

from store.models import Order
from store.services.cashfree import (
    CashfreeError,
    fetch_refund,
    normalize_refund_status,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Sync pending cancelled-order refunds from Cashfree (schedule periodically)'

    def handle(self, *args, **options):
        orders = Order.objects.filter(
            cancelled_at__isnull=False,
            refund_status__in=('pending', 'processing'),
        ).exclude(
            cashfree_order_id='',
        ).exclude(
            refund_reference='',
        )
        checked = updated = failed = 0

        for order in orders.iterator(chunk_size=100):
            checked += 1
            try:
                refund = fetch_refund(
                    order.cashfree_order_id,
                    order.refund_reference,
                )
                raw_status = refund.get('refund_status') or refund.get('status')
                if not raw_status:
                    raise CashfreeError(
                        'Cashfree refund response did not include a status.'
                    )
                refund_status = normalize_refund_status(raw_status)
                with transaction.atomic():
                    current = Order.objects.select_for_update().get(pk=order.pk)
                    if (
                        current.refund_reference != order.refund_reference
                        or current.refund_status not in ('pending', 'processing')
                    ):
                        continue
                    if current.refund_status != refund_status:
                        current.refund_status = refund_status
                        current.save(update_fields=['refund_status', 'updated_at'])
                        updated += 1
                        self.stdout.write(
                            f'Synced {current.order_number}: {refund_status}'
                        )
            except CashfreeError as exc:
                failed += 1
                logger.warning(
                    'Cashfree refund sync failed for %s: %s',
                    order.order_number,
                    exc,
                )

        self.stdout.write(self.style.SUCCESS(
            f'Refund sync complete: {updated} updated, {failed} failed '
            f'out of {checked} checked.'
        ))
