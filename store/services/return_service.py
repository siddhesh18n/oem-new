"""Business logic for returns, reverse pickup and return-shipping payments.

Invariants enforced here:

* Every return is attached to the original :class:`~store.models.Order`.
* Return shipping is paid through Cashfree with a gateway order id derived from
  the internal Return ID — no sales order, sales invoice or new order number is
  created for the return shipping charge.
* A reverse pickup is booked ONLY after the gateway confirms payment.
* Every status change is recorded in :class:`ReturnStatusHistory` and the
  customer is emailed at each important stage.
"""

import json
import logging
import re
import time
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from ..models import (
    OrderItem, ReturnItem, ReturnPartnerRate, ReturnPaymentTransaction,
    ReturnRequest, ReturnStatusHistory,
)
from . import cashfree as cashfree_service, email_service, return_shipping

logger = logging.getLogger(__name__)

PAID_STATUSES = cashfree_service.PAID_STATUSES
FAILED_STATUSES = cashfree_service.FAILED_STATUSES

STATUS_FLOW = [
    ReturnRequest.STATUS_RETURN_REQUESTED,
    ReturnRequest.STATUS_PARTNER_SELECTED,
    ReturnRequest.STATUS_PAYMENT_PENDING,
    ReturnRequest.STATUS_PAYMENT_SUCCESSFUL,
    ReturnRequest.STATUS_REVERSE_PICKUP_BOOKED,
    ReturnRequest.STATUS_PICKUP_SCHEDULED,
    ReturnRequest.STATUS_PRODUCT_PICKED_UP,
    ReturnRequest.STATUS_IN_TRANSIT,
    ReturnRequest.STATUS_DELIVERED_TO_WAREHOUSE,
    ReturnRequest.STATUS_QUALITY_CHECK_PENDING,
    ReturnRequest.STATUS_RETURN_APPROVED,
    ReturnRequest.STATUS_REFUND_INITIATED,
    ReturnRequest.STATUS_RETURN_COMPLETED,
]

EMAIL_FOR_STATUS = {
    ReturnRequest.STATUS_RETURN_REQUESTED: 'return_requested',
    ReturnRequest.STATUS_PARTNER_SELECTED: 'partner_selected',
    ReturnRequest.STATUS_PAYMENT_PENDING: 'payment_pending',
    ReturnRequest.STATUS_PAYMENT_SUCCESSFUL: 'payment_confirmed',
    ReturnRequest.STATUS_PRODUCT_PICKED_UP: 'product_picked_up',
    ReturnRequest.STATUS_IN_TRANSIT: 'in_transit',
    ReturnRequest.STATUS_DELIVERED_TO_WAREHOUSE: 'delivered_to_warehouse',
    ReturnRequest.STATUS_RETURN_REJECTED: 'return_rejected',
    ReturnRequest.STATUS_REFUND_INITIATED: 'refund_initiated',
    ReturnRequest.STATUS_RETURN_COMPLETED: 'return_completed',
}


class ReturnWorkflowError(Exception):
    """Raised when a return cannot legally progress to the requested stage."""


# ---------------------------------------------------------------------------
# Audit / status helpers
# ---------------------------------------------------------------------------

def record_status(return_request, status, note='', user=None, send_email=True):
    """Persist a status change plus its audit trail (and optionally email)."""
    if status not in dict(ReturnRequest.STATUS_CHOICES):
        raise ReturnWorkflowError(f'Unknown return status: {status}')
    if status == return_request.status and not note:
        return return_request
    previous = return_request.status
    return_request.status = status
    return_request.save(update_fields=['status', 'updated_at'])
    ReturnStatusHistory.objects.create(
        return_request=return_request,
        status=status,
        note=note or (f'Status changed from {previous} to {status}.' if previous != status else ''),
        changed_by=user,
    )
    if send_email and status in EMAIL_FOR_STATUS:
        email_service.send_return_email(return_request, EMAIL_FOR_STATUS[status])
    return return_request


def _status_index(status):
    try:
        return STATUS_FLOW.index(status)
    except ValueError:
        return -1


def _load_json(value):
    try:
        parsed = json.loads(value or '{}')
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _dump_json(value):
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return '{}'


# ---------------------------------------------------------------------------
# Return request creation & live rate comparison
# ---------------------------------------------------------------------------

def _validate_return_items(order, requested_items):
    if not requested_items:
        raise ReturnWorkflowError('Select at least one item to return.')
    validated = {}
    already_returned = {}
    existing = ReturnRequest.objects.filter(order=order).exclude(
        status__in=ReturnRequest.TERMINAL_STATUSES
    ).prefetch_related('items')
    for previous in existing:
        for line in previous.items.all():
            already_returned[line.order_item_id] = (
                already_returned.get(line.order_item_id, 0) + line.quantity
            )
    for entry in requested_items:
        try:
            item_id = int(entry.get('order_item_id'))
            quantity = int(entry.get('quantity'))
        except (TypeError, ValueError):
            raise ReturnWorkflowError('Invalid return item selection.')
        item = OrderItem.objects.filter(id=item_id, order=order).first()
        if item is None:
            raise ReturnWorkflowError('One of the selected items does not belong to this order.')
        if quantity <= 0:
            raise ReturnWorkflowError('Return quantity must be positive.')
        total = validated.get(item_id, 0) + quantity
        if total + already_returned.get(item_id, 0) > item.quantity:
            raise ReturnWorkflowError(
                f'Cannot return more than the ordered quantity of {item.sku or item.product.name}.'
            )
        validated[item_id] = total
    return validated


def create_return_request(order, user, requested_items, reason='other',
                          reason_details='', pickup_details=None):
    """Create a return linked to ``order`` and fetch live partner rates."""
    if order.status != 'delivered':
        raise ReturnWorkflowError('Returns can only be requested for delivered orders.')
    if ReturnRequest.objects.filter(order=order).exclude(
        status__in=ReturnRequest.TERMINAL_STATUSES
    ).exists():
        raise ReturnWorkflowError('An active return already exists for this order.')
    validated_items = _validate_return_items(order, requested_items)

    details = pickup_details or {}
    with transaction.atomic():
        return_request = ReturnRequest.objects.create(
            order=order,
            user=user,
            reason=reason,
            reason_details=(reason_details or '')[:1000],
            pickup_name=(details.get('pickup_name') or order.customer_name or '')[:200],
            pickup_address=details.get('pickup_address') or order.shipping_address,
            pickup_city=details.get('pickup_city') or order.shipping_city,
            pickup_state=details.get('pickup_state') or order.shipping_state,
            pickup_pincode=details.get('pickup_pincode') or order.shipping_zipcode,
            pickup_phone=details.get('pickup_phone') or order.customer_mobile,
        )
        for item_id, quantity in validated_items.items():
            ReturnItem.objects.create(
                return_request=return_request,
                order_item_id=item_id,
                quantity=quantity,
                reason=reason,
            )
        ReturnStatusHistory.objects.create(
            return_request=return_request,
            status=ReturnRequest.STATUS_RETURN_REQUESTED,
            note='Return request created against the original order.',
            changed_by=user,
        )

    email_service.send_return_email(return_request, 'return_requested')
    try:
        refresh_return_quotes(return_request)
    except ReturnWorkflowError as exc:
        return_request.rates_snapshot = _dump_json({'error': str(exc)})
        return_request.save(update_fields=['rates_snapshot', 'updated_at'])
        logger.warning('Live return rates unavailable for %s: %s', return_request.return_id, exc)
    return return_request


def _quote_as_dict(quote):
    return {
        'provider': quote.provider,
        'provider_name': quote.provider_name,
        'courier_id': quote.courier_id,
        'courier_name': quote.courier_name,
        'actual_charge': str(return_shipping.money(quote.actual_charge)),
        'platform_charge': str(return_shipping.platform_charge()),
        'customer_charge': str(return_shipping.customer_price(quote.actual_charge)),
        'estimated_days': str(quote.estimated_days) if quote.estimated_days is not None else '',
    }


def refresh_return_quotes(return_request):
    """Replace the stored rates with a fresh live comparison."""
    if return_request.payment_status == 'paid':
        raise ReturnWorkflowError('Return shipping has already been paid; rates are locked.')
    quotes = return_shipping.fetch_live_quotes(return_request)
    charge = return_shipping.platform_charge()
    with transaction.atomic():
        existing = {
            (rate.provider, rate.courier_id): rate
            for rate in return_request.partner_rates.all()
        }
        seen = set()
        for quote in quotes:
            key = (quote.provider, str(quote.courier_id))
            seen.add(key)
            rate = existing.get(key)
            if rate is None:
                rate = ReturnPartnerRate(return_request=return_request, **{
                    'provider': quote.provider,
                    'provider_name': quote.provider_name,
                    'courier_id': str(quote.courier_id),
                })
            rate.provider_name = quote.provider_name
            rate.courier_name = quote.courier_name
            rate.actual_charge = return_shipping.money(quote.actual_charge)
            rate.platform_charge = charge
            rate.customer_charge = return_shipping.customer_price(quote.actual_charge)
            rate.estimated_days = quote.estimated_days
            rate.is_available = True
            rate.raw_quote = _dump_json(quote.raw)
            rate.save()
        stale = [rate for key, rate in existing.items() if key not in seen]
        for rate in stale:
            if return_request.selected_rate_id == rate.pk:
                return_request.selected_rate = None
                return_request.selected_provider = ''
                return_request.selected_provider_name = ''
                return_request.actual_shipping_cost = Decimal('0')
                return_request.platform_charge = charge
                return_request.customer_charge = Decimal('0')
            rate.delete()
        return_request.rates_snapshot = _dump_json({
            'quotes': [_quote_as_dict(q) for q in quotes],
            'fetched_at': timezone.now().isoformat(),
        })
        return_request.quotes_fetched_at = timezone.now()
        return_request.save(update_fields=[
            'rates_snapshot', 'quotes_fetched_at', 'selected_rate', 'selected_provider',
            'selected_provider_name', 'actual_shipping_cost', 'platform_charge',
            'customer_charge', 'updated_at',
        ])
    return return_request


def lowest_rate(return_request):
    return return_request.partner_rates.filter(is_available=True).order_by(
        'actual_charge', 'provider', 'courier_id'
    ).first()


def select_delivery_partner(return_request, rate_id, user=None):
    if return_request.payment_status == 'paid':
        raise ReturnWorkflowError('Delivery partner is locked after payment.')
    if return_request.status in ReturnRequest.TERMINAL_STATUSES:
        raise ReturnWorkflowError('This return has already been closed.')
    if return_request.reverse_awb:
        raise ReturnWorkflowError('Reverse pickup has already been booked.')
    rate = ReturnPartnerRate.objects.filter(
        id=rate_id, return_request=return_request, is_available=True
    ).first()
    if rate is None:
        raise ReturnWorkflowError('The selected delivery partner is not available.')

    first_selection = return_request.selected_rate_id != rate.pk
    return_request.selected_rate = rate
    return_request.selected_provider = rate.provider
    return_request.selected_provider_name = rate.provider_name or rate.provider
    return_request.selected_courier_id = rate.courier_id
    return_request.actual_shipping_cost = return_shipping.money(rate.actual_charge)
    return_request.platform_charge = return_shipping.money(rate.platform_charge)
    return_request.customer_charge = return_shipping.money(rate.customer_charge)
    return_request.save(update_fields=[
        'selected_rate', 'selected_provider', 'selected_provider_name',
        'selected_courier_id', 'actual_shipping_cost', 'platform_charge',
        'customer_charge', 'updated_at',
    ])
    if first_selection:
        record_status(return_request, ReturnRequest.STATUS_PARTNER_SELECTED, user=user)
    if return_request.status != ReturnRequest.STATUS_PAYMENT_PENDING:
        record_status(return_request, ReturnRequest.STATUS_PAYMENT_PENDING, user=user)
    return return_request


# ---------------------------------------------------------------------------
# Return shipping payment (Cashfree) — no sales order / invoice is created
# ---------------------------------------------------------------------------

def _fetch_gateway_status(gateway_order_id):
    try:
        result = cashfree_service.fetch_order(gateway_order_id)
    except cashfree_service.CashfreeError as exc:
        raise ReturnWorkflowError(str(exc)) from exc
    if not isinstance(result, dict):
        raise ReturnWorkflowError('Invalid payment gateway status response.')
    return cashfree_service.normalize_order(result)


def _gateway_phone(return_request):
    digits = re.sub(r'\D', '', return_request.pickup_phone or '')
    if len(digits) > 10:
        digits = digits[-10:]
    return digits if len(digits) == 10 else '9999999999'


def _payment_link(return_request, request, gateway_order_id):
    """Create a PG v2 order and return our return-payment checkout URL."""
    callback_url = cashfree_service.build_callback_url(
        request, f'/returns/{return_request.return_id}/payment/callback/'
    )
    try:
        result = cashfree_service.create_order(
            order_id=gateway_order_id,
            amount=return_request.customer_charge,
            customer_id=return_request.order.user_id,
            customer_name=(
                return_request.order.customer_name
                or return_request.order.user.get_full_name()
                or return_request.order.user.email
            ),
            customer_email=return_request.order.user.email,
            customer_phone=_gateway_phone(return_request),
            note=(
                f'Return shipping for order '
                f'{return_request.order.order_number} / return '
                f'{return_request.return_id}'
            ),
            return_url=callback_url,
            notify_url=callback_url,
        )
    except cashfree_service.CashfreeError as exc:
        raise ReturnWorkflowError(str(exc)) from exc

    return reverse('return_payment_checkout', args=[return_request.return_id]), result


def start_return_payment(return_request, request):
    """Start a payment attempt; returns (payment_link, in_progress)."""
    if return_request.payment_status == 'paid':
        raise ReturnWorkflowError('Return shipping has already been paid.')
    if not return_request.selected_rate_id:
        raise ReturnWorkflowError('Select a delivery partner before paying.')
    if return_request.customer_charge <= 0:
        raise ReturnWorkflowError('Invalid return shipping amount.')

    pending = return_request.payment_transactions.filter(status='pending').first()
    if pending and pending.gateway_order_id:
        # A previous link may already have been paid. Verify before allowing a
        # second collection — this is the duplicate-payment guard.
        try:
            status_response = _fetch_gateway_status(pending.gateway_order_id)
            confirm_return_payment(return_request, status_response)
        except Exception as exc:
            logger.warning(
                'Could not verify pending return payment %s: %s',
                pending.gateway_order_id, exc,
            )
        if return_request.payment_status != 'paid':
            return None, True

    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        if locked.payment_status == 'paid':
            raise ReturnWorkflowError('Return shipping has already been paid.')
        attempt = locked.payment_attempts + 1
        gateway_order_id = f'RET-{locked.return_id}-{attempt}'
        link, gateway_response = _payment_link(locked, request, gateway_order_id)
        locked.payment_attempts = attempt
        locked.cashfree_order_id = gateway_order_id
        locked.cashfree_payment_session_id = (
            gateway_response.get('payment_session_id') or ''
        )
        locked.payment_status = 'pending'
        locked.gateway_response = _dump_json(gateway_response)
        locked.save(update_fields=[
            'payment_attempts', 'cashfree_order_id',
            'cashfree_payment_session_id', 'payment_status',
            'gateway_response', 'updated_at',
        ])
        ReturnPaymentTransaction.objects.create(
            return_request=locked,
            gateway_order_id=gateway_order_id,
            amount=locked.customer_charge,
            status='pending',
            gateway_response=_dump_json(gateway_response),
        )
        if locked.status != ReturnRequest.STATUS_PAYMENT_PENDING:
            record_status(locked, ReturnRequest.STATUS_PAYMENT_PENDING)
    return_request.refresh_from_db()
    return link, False


def confirm_return_payment(return_request, status_response):
    """Confirm a gateway PAID response exactly once, then book reverse pickup."""
    order_status = str(status_response.get('orderStatus') or '').strip().upper()
    if order_status not in PAID_STATUSES | FAILED_STATUSES:
        return False, order_status or 'PENDING'

    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        if locked.payment_status == 'paid':
            if order_status in FAILED_STATUSES:
                return False, order_status.lower()
            return False, 'already_paid'
        if order_status in FAILED_STATUSES:
            locked.payment_status = 'failed'
            locked.gateway_response = _dump_json(status_response)
            locked.save(update_fields=['payment_status', 'gateway_response', 'updated_at'])
            locked.payment_transactions.filter(
                gateway_order_id=locked.cashfree_order_id, status='pending'
            ).update(
                status='failed',
                error_message=str(status_response.get('message') or order_status),
                gateway_response=_dump_json(status_response),
            )
            return False, order_status.lower()

        reference = (
            status_response.get('referenceId')
            or status_response.get('paymentReferenceId')
            or locked.cashfree_order_id
            or ''
        )
        locked.payment_status = 'paid'
        locked.payment_transaction_id = str(reference)
        locked.cashfree_reference_id = str(reference)
        locked.paid_at = timezone.now()
        locked.gateway_response = _dump_json(status_response)
        locked.save(update_fields=[
            'payment_status', 'payment_transaction_id', 'cashfree_reference_id',
            'paid_at', 'gateway_response', 'updated_at',
        ])
        locked.payment_transactions.filter(
            gateway_order_id=locked.cashfree_order_id, status='pending'
        ).update(
            status='paid', reference_id=str(reference), gateway_response=_dump_json(status_response)
        )
        if locked.status != ReturnRequest.STATUS_PAYMENT_SUCCESSFUL:
            record_status(locked, ReturnRequest.STATUS_PAYMENT_SUCCESSFUL, send_email=False)

    return_request.refresh_from_db()
    email_service.send_return_email(return_request, 'payment_confirmed')

    if not return_request.reverse_awb:
        try:
            book_reverse_pickup(return_request)
        except Exception as exc:
            logger.exception(
                'Reverse pickup booking failed after payment for %s',
                return_request.return_id,
            )
            return_request.booking_error = str(exc)[:1000]
            return_request.save(update_fields=['booking_error', 'updated_at'])
    return True, 'paid'


def verify_return_payment(return_request, attempts=3):
    """Verify a return payment with the gateway (browser callback or webhook)."""
    gateway_order_id = return_request.cashfree_order_id
    if not gateway_order_id:
        return False, 'missing_gateway_order'
    status_response = None
    for attempt in range(attempts):
        try:
            status_response = _fetch_gateway_status(gateway_order_id)
            break
        except Exception as exc:
            logger.warning(
                'Return gateway status check failed for %s (%s/%s): %s',
                gateway_order_id, attempt + 1, attempts, exc,
            )
            if attempt < attempts - 1:
                time.sleep(2)
    if status_response is None:
        return False, 'verification_unavailable'
    return confirm_return_payment(return_request, status_response)


# ---------------------------------------------------------------------------
# Reverse pickup booking & tracking
# ---------------------------------------------------------------------------

def _quote_from_rate(rate):
    return return_shipping.ReturnQuote(
        provider=rate.provider,
        provider_name=rate.provider_name,
        courier_id=rate.courier_id,
        courier_name=rate.courier_name,
        actual_charge=rate.actual_charge,
        estimated_days=rate.estimated_days,
        raw=_load_json(rate.raw_quote),
    )


def book_reverse_pickup(return_request, user=None):
    """Book the reverse pickup. Requires a confirmed payment and a selected rate."""
    if return_request.payment_status != 'paid':
        raise ReturnWorkflowError('Reverse pickup cannot be booked before payment is confirmed.')
    if return_request.reverse_awb:
        raise ReturnWorkflowError('Reverse pickup is already booked for this return.')
    rate = return_request.selected_rate
    if rate is None:
        raise ReturnWorkflowError('No delivery partner is selected for this return.')

    result = return_shipping.book_with_provider(
        return_request, return_request.selected_provider, _quote_from_rate(rate)
    )
    return_request.shiprocket_order_id = result.get('shiprocket_order_id', '')
    return_request.shipment_id = result.get('shipment_id', '')
    return_request.reverse_awb = result.get('awb', '')
    return_request.courier_name = result.get('courier_name', '') or rate.courier_name
    return_request.tracking_url = result.get('tracking_url', '')
    return_request.tracking_status = result.get('tracking_status', '')
    return_request.pickup_status = result.get('pickup_status', '')
    return_request.logistics_response = _dump_json(result.get('responses', {}))
    return_request.booked_at = timezone.now()
    return_request.booking_error = ''
    return_request.save(update_fields=[
        'shiprocket_order_id', 'shipment_id', 'reverse_awb', 'courier_name',
        'tracking_url', 'tracking_status', 'pickup_status', 'logistics_response',
        'booked_at', 'booking_error', 'updated_at',
    ])
    record_status(
        return_request, ReturnRequest.STATUS_REVERSE_PICKUP_BOOKED,
        note=f'Reverse AWB {return_request.reverse_awb} generated.', user=user,
        send_email=False,
    )
    record_status(
        return_request, ReturnRequest.STATUS_PICKUP_SCHEDULED,
        note='Pickup scheduled with the selected delivery partner.', user=user,
        send_email=False,
    )
    email_service.send_return_email(return_request, 'pickup_booked')
    email_service.send_return_email(return_request, 'pickup_confirmed')
    return return_request


def retry_reverse_booking(return_request, user=None):
    if return_request.reverse_awb:
        raise ReturnWorkflowError('Reverse pickup is already booked.')
    return book_reverse_pickup(return_request, user=user)


TRACKING_STATUS_MAP = (
    ('picked_up', ReturnRequest.STATUS_PRODUCT_PICKED_UP),
    ('pickup', ReturnRequest.STATUS_PRODUCT_PICKED_UP),
    ('out_for_delivery', ReturnRequest.STATUS_IN_TRANSIT),
    ('in_transit', ReturnRequest.STATUS_IN_TRANSIT),
    ('shipped', ReturnRequest.STATUS_IN_TRANSIT),
    ('delivered', ReturnRequest.STATUS_DELIVERED_TO_WAREHOUSE),
    ('warehouse', ReturnRequest.STATUS_DELIVERED_TO_WAREHOUSE),
)


def _map_tracking_status(raw_status):
    text = str(raw_status or '').strip().lower().replace('-', '_')
    for token, status in TRACKING_STATUS_MAP:
        if token in text:
            return status
    return None


def sync_return_tracking(return_request, user=None):
    """Poll the selected partner and advance the return timeline."""
    if not return_request.reverse_awb:
        return return_request
    try:
        result = return_shipping.track_with_provider(
            return_request, return_request.selected_provider
        )
    except Exception as exc:
        logger.warning('Return tracking sync failed for %s: %s', return_request.return_id, exc)
        return return_request

    raw_status = result.get('status', '')
    return_request.tracking_status = raw_status or return_request.tracking_status
    return_request.last_tracking_sync = timezone.now()
    return_request.logistics_response = _dump_json(result.get('raw', {}))
    return_request.save(update_fields=[
        'tracking_status', 'last_tracking_sync', 'logistics_response', 'updated_at'
    ])
    mapped = _map_tracking_status(raw_status)
    if mapped and _status_index(mapped) > _status_index(return_request.status) \
            and return_request.status not in ReturnRequest.TERMINAL_STATUSES:
        record_status(return_request, mapped, note=f'Partner tracking: {raw_status}', user=user)
        if mapped == ReturnRequest.STATUS_DELIVERED_TO_WAREHOUSE:
            record_status(
                return_request, ReturnRequest.STATUS_QUALITY_CHECK_PENDING,
                note='Product received at warehouse; quality check pending.', user=user,
                send_email=False,
            )
    return return_request


def mark_pickup_confirmed(return_request, note='', user=None):
    """Explicitly send the pickup-confirmation email (webhook / admin)."""
    email_service.send_return_email(
        return_request, 'pickup_confirmed', {'extra_note': note}
    )


# ---------------------------------------------------------------------------
# Quality check, refund and completion (admin-driven)
# ---------------------------------------------------------------------------

def _returned_refund_amount(return_request):
    total = Decimal('0.00')
    for line in return_request.items.select_related('order_item'):
        item = line.order_item
        ratio = Decimal(line.quantity) / Decimal(item.quantity)
        total += (item.price + item.tax_amount) * ratio
    return total.quantize(Decimal('0.01'))


def _restore_returned_stock(return_request, user=None):
    from ..inventory import receive_stock

    store = return_request.order.assigned_store
    if store is None:
        logger.warning(
            'No assigned store for %s; returned stock was not restored.',
            return_request.order.order_number,
        )
        return False
    for line in return_request.items.select_related('order_item'):
        receive_stock(
            store,
            line.order_item.product,
            line.quantity,
            variant=line.order_item.variant,
            stock_type='return',
            reference_type='return_request',
            reference_id=return_request.return_id,
            note='Customer return approved after quality check.',
            user=user,
        )
    return True


def _create_return_credit_note(return_request):
    from .gst import create_credit_note

    invoice = return_request.order.gst_invoices.first()
    if invoice is None:
        return None
    quantities = {
        line.order_item_id: line.quantity
        for line in return_request.items.all()
    }
    try:
        return create_credit_note(
            invoice,
            quantities,
            f'Customer return {return_request.return_id}',
        )
    except Exception as exc:
        logger.warning(
            'Credit note creation failed for %s: %s', return_request.return_id, exc
        )
        return None


def admin_update_status(return_request, new_status, note='', user=None,
                        qc_notes='', rejection_reason='', refund_reference=''):
    """Apply an admin decision with stock/refund side-effects and notifications."""
    if new_status not in dict(ReturnRequest.STATUS_CHOICES):
        raise ReturnWorkflowError('Unknown return status.')
    if return_request.status in ReturnRequest.TERMINAL_STATUSES:
        raise ReturnWorkflowError('This return has already been closed.')

    changes = {}
    if qc_notes:
        changes['qc_notes'] = qc_notes[:2000]
    if rejection_reason:
        changes['rejection_reason'] = rejection_reason[:2000]
    if new_status == ReturnRequest.STATUS_RETURN_APPROVED:
        changes['refund_amount'] = _returned_refund_amount(return_request)
    if new_status == ReturnRequest.STATUS_REFUND_INITIATED:
        changes['refund_status'] = 'initiated'
        changes['refund_reference'] = refund_reference[:100]
        changes['refund_initiated_at'] = timezone.now()
        if return_request.refund_amount is None:
            changes['refund_amount'] = _returned_refund_amount(return_request)
    if new_status == ReturnRequest.STATUS_RETURN_COMPLETED:
        changes['completed_at'] = timezone.now()
        if return_request.refund_status == 'initiated':
            changes['refund_status'] = 'completed'
    if changes:
        for field, value in changes.items():
            setattr(return_request, field, value)
        return_request.save(update_fields=list(changes) + ['updated_at'])

    record_status(return_request, new_status, note=note, user=user)

    if new_status == ReturnRequest.STATUS_RETURN_APPROVED:
        try:
            _restore_returned_stock(return_request, user=user)
        except Exception as exc:
            logger.exception('Returned stock restoration failed for %s', return_request.return_id)
        _create_return_credit_note(return_request)
        email_service.send_return_email(
            return_request, 'quality_check', {'quality_result': 'approved'}
        )
    elif new_status == ReturnRequest.STATUS_RETURN_REJECTED:
        email_service.send_return_email(
            return_request, 'quality_check', {'quality_result': 'rejected'}
        )
    elif new_status == ReturnRequest.STATUS_REFUND_INITIATED:
        email_service.send_return_email(return_request, 'refund_initiated')
    elif new_status == ReturnRequest.STATUS_RETURN_COMPLETED:
        order = return_request.order
        if order.status != 'returned':
            order.status = 'returned'
            order.save(update_fields=['status'])
    return return_request
