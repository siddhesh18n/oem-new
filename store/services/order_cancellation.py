"""Customer order cancellation with automatic Cashfree refund.

The cancellation flow intentionally keeps the order cancelled even when the
refund cannot be started (for example because Cashfree is temporarily
unreachable). In that case the refund is marked ``failed`` and the order is
left for manual review by the admin team.
"""

import logging
import uuid

from django.db import transaction
from django.utils import timezone

from ..inventory import receive_stock
from ..models import Order, TrackingHistory
from . import cashfree as cashfree_service

logger = logging.getLogger(__name__)


class OrderCancellationError(Exception):
    """Raised when an order cannot be cancelled in its current state."""


def _restore_allocated_stock(order, store, user=None):
    """Return stock that was issued when the order was allocated."""
    grouped = {}
    for item in order.items.select_related('product', 'variant').filter(
        variant__isnull=False
    ):
        key = (item.product_id, item.variant_id)
        entry = grouped.setdefault(
            key,
            {
                'product': item.product,
                'variant': item.variant,
                'quantity': 0,
            },
        )
        entry['quantity'] += item.quantity

    restored = 0
    for entry in grouped.values():
        if entry['quantity'] <= 0:
            continue
        receive_stock(
            store,
            entry['product'],
            entry['quantity'],
            entry['variant'],
            stock_type='return',
            reference_type='order_cancellation',
            reference_id=order.order_number,
            note='Stock restored because the customer cancelled the order.',
            user=user,
        )
        restored += entry['quantity']
    return restored


def _refund_eligible(order):
    return bool(
        order.payment_status == 'completed'
        and order.payment_method != 'cod'
        and order.cashfree_order_id
        and order.total_amount
        and order.total_amount > 0
    )


def _cancel_shipment(order):
    """Try to cancel an existing Shiprocket order.

    Returns ``(cancelled, error_message)``. A logistics failure must not stop
    the customer-facing cancellation; it is recorded for the admin team.
    """
    if not order.shiprocket_order_id or order.shipping_status == 'cancelled':
        return False, ''

    from .shiprocket import cancel_shiprocket_order

    try:
        cancel_shiprocket_order(order.shiprocket_order_id)
    except Exception as exc:  # ShiprocketError / network / configuration
        logger.error(
            'Shiprocket cancellation failed for order %s: %s',
            order.order_number,
            exc,
        )
        return False, str(exc)

    return True, ''


def _initiate_refund(order):
    """Start a full Cashfree refund after the cancellation has committed."""
    refund_request_id = (
        f'RF{order.order_number}{uuid.uuid4().hex[:8].upper()}'
    )[:40]
    try:
        data = cashfree_service.create_refund(
            order_id=order.cashfree_order_id,
            amount=order.refund_amount or order.total_amount,
            refund_id=refund_request_id,
            note=f'Refund for cancelled order {order.order_number}',
        )
    except Exception as exc:
        logger.error(
            'Cashfree refund failed for cancelled order %s: %s',
            order.order_number,
            exc,
        )
        order.refund_status = 'failed'
        order.refund_reference = refund_request_id
        order.save(update_fields=['refund_status', 'refund_reference'])
        return order

    status = cashfree_service.normalize_refund_status(
        data.get('refund_status') or data.get('status')
    )
    reference = (
        data.get('cf_refund_id')
        or data.get('refund_id')
        or refund_request_id
    )
    order.refund_status = status
    order.refund_reference = str(reference)[:100]
    order.save(update_fields=['refund_status', 'refund_reference'])
    return order


def refund_cancelled_order(order):
    """Refund a cancelled order when a late payment is confirmed.

    Customers may cancel an unpaid order while a payment is still in flight.
    If Cashfree later reports that payment as successful, the cancellation is
    kept and the money is refunded automatically.
    """
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.status != 'cancelled' or not _refund_eligible(locked):
            return locked
        if locked.refund_status not in ('not_applicable', 'not_initiated'):
            return locked
        now = timezone.now()
        locked.refund_status = 'processing'
        locked.refund_amount = locked.total_amount
        locked.refund_initiated_at = now
        locked.save(update_fields=[
            'refund_status', 'refund_amount', 'refund_initiated_at',
        ])

    locked = _initiate_refund(locked)
    locked.refresh_from_db()
    return locked


def cancel_order(order, *, reason='', user=None):
    """Cancel an order, restore stock and initiate an automatic refund.

    Returns a result dict describing what happened. Raises
    :class:`OrderCancellationError` when the order is not cancellable.
    """
    with transaction.atomic():
        locked = (
            Order.objects.select_for_update()
            .select_related('assigned_store')
            .get(pk=order.pk)
        )
        if not locked.can_cancel:
            raise OrderCancellationError(
                'This order can no longer be cancelled. '
                'Please contact support if you need help.'
            )

        previous_store = locked.assigned_store
        should_restore = bool(
            previous_store
            and locked.allocated_at
            and not locked.is_backorder
        )
        restored_units = 0
        if should_restore:
            restored_units = _restore_allocated_stock(
                locked, previous_store, user=user
            )

        shiprocket_cancelled, shiprocket_error = _cancel_shipment(locked)

        refund_eligible = _refund_eligible(locked)
        now = timezone.now()
        locked.status = 'cancelled'
        locked.cancelled_at = now
        locked.cancellation_reason = (reason or '').strip()
        locked.reassigned_from = previous_store
        locked.assigned_store = None
        locked.allocated_at = None
        locked.is_backorder = False
        if shiprocket_cancelled:
            locked.shipping_status = 'cancelled'
        if refund_eligible:
            locked.refund_status = 'processing'
            locked.refund_amount = locked.total_amount
            locked.refund_initiated_at = now
        else:
            locked.refund_status = 'not_applicable'
            locked.refund_amount = None

        locked.save(update_fields=[
            'status', 'cancelled_at', 'cancellation_reason',
            'reassigned_from', 'assigned_store', 'allocated_at',
            'is_backorder', 'shipping_status', 'refund_status',
            'refund_amount', 'refund_initiated_at',
        ])

        remarks = 'Order cancelled by the customer.'
        if restored_units:
            remarks += f' {restored_units} unit(s) restored to stock.'
        if shiprocket_cancelled:
            remarks += ' Shiprocket shipment cancelled.'
        if shiprocket_error:
            remarks += f' Shiprocket cancellation failed: {shiprocket_error}'
        if refund_eligible:
            remarks += ' Cashfree refund initiated.'
        TrackingHistory.objects.create(
            order=locked,
            status='cancelled',
            location='',
            remarks=remarks,
        )

        cancelled_order = locked

    if refund_eligible:
        cancelled_order = _initiate_refund(cancelled_order)

    cancelled_order.refresh_from_db()
    return {
        'order': cancelled_order,
        'restored_units': restored_units,
        'shiprocket_cancelled': shiprocket_cancelled,
        'shiprocket_error': shiprocket_error,
        'refund_initiated': refund_eligible,
        'refund_status': cancelled_order.refund_status,
        'refund_reference': cancelled_order.refund_reference,
    }
