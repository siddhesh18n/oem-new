"""Customer-facing return request, partner selection, payment and tracking."""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Order, ReturnRequest
from .services import cashfree as cashfree_service, return_service
from .services.return_shipping import ReturnShippingError

logger = logging.getLogger(__name__)


def _customer_return(request, return_id):
    return get_object_or_404(
        ReturnRequest.objects.select_related('order', 'selected_rate')
        .prefetch_related('items__order_item__product', 'partner_rates', 'history'),
        return_id=return_id,
        user=request.user,
    )


@login_required
def request_return(request, order_number):
    """Start a return from order history. Always keeps the original Order ID."""
    order = get_object_or_404(
        Order.objects.prefetch_related('items__product', 'items__variant'),
        order_number=order_number,
        user=request.user,
    )
    existing = ReturnRequest.objects.filter(order=order).exclude(
        status__in=ReturnRequest.TERMINAL_STATUSES
    ).first()
    if existing:
        messages.info(request, 'You already have an active return for this order.')
        return redirect('return_detail', return_id=existing.return_id)
    if order.status != 'delivered':
        messages.error(request, 'Returns can only be requested after delivery.')
        return redirect('profile_orders')

    if request.method == 'POST':
        item_ids = request.POST.getlist('order_item_id')
        requested_items = []
        for item_id in item_ids:
            raw_qty = request.POST.get(f'quantity_{item_id}', '1')
            try:
                quantity = int(raw_qty)
            except (TypeError, ValueError):
                quantity = 0
            requested_items.append({'order_item_id': item_id, 'quantity': quantity})
        try:
            return_request = return_service.create_return_request(
                order,
                request.user,
                requested_items,
                reason=request.POST.get('reason', 'other'),
                reason_details=request.POST.get('reason_details', ''),
                pickup_details={
                    'pickup_name': request.POST.get('pickup_name', ''),
                    'pickup_address': request.POST.get('pickup_address', ''),
                    'pickup_city': request.POST.get('pickup_city', ''),
                    'pickup_state': request.POST.get('pickup_state', ''),
                    'pickup_pincode': request.POST.get('pickup_pincode', ''),
                    'pickup_phone': request.POST.get('pickup_phone', ''),
                },
            )
            messages.success(
                request,
                f'Return {return_request.return_id} created against order '
                f'#{order.order_number}. Compare delivery partners below.',
            )
            return redirect('return_select_partner', return_id=return_request.return_id)
        except return_service.ReturnWorkflowError as exc:
            messages.error(request, str(exc))

    return render(request, 'store/return/request_return.html', {
        'order': order,
        'reasons': ReturnRequest.REASON_CHOICES,
    })


@login_required
def select_return_partner(request, return_id):
    """Show live reverse-pickup rates; lowest cost preselected."""
    return_request = _customer_return(request, return_id)
    if return_request.payment_status == 'paid':
        return redirect('return_detail', return_id=return_request.return_id)

    if request.method == 'POST':
        if request.POST.get('action') == 'refresh':
            try:
                return_service.refresh_return_quotes(return_request)
                messages.success(request, 'Live delivery partner rates have been refreshed.')
            except (ReturnShippingError, return_service.ReturnWorkflowError) as exc:
                messages.error(request, str(exc))
            return redirect('return_select_partner', return_id=return_request.return_id)
        try:
            return_service.select_delivery_partner(
                return_request, request.POST.get('rate_id'), user=request.user
            )
            messages.success(
                request,
                f'{return_request.selected_provider_name} selected. '
                f'Payable amount: ₹{return_request.customer_charge}.',
            )
            return redirect('return_payment', return_id=return_request.return_id)
        except return_service.ReturnWorkflowError as exc:
            messages.error(request, str(exc))

    rates = list(return_request.partner_rates.filter(is_available=True))
    if not rates:
        try:
            return_service.refresh_return_quotes(return_request)
            rates = list(return_request.partner_rates.filter(is_available=True))
        except (ReturnShippingError, return_service.ReturnWorkflowError) as exc:
            messages.warning(request, str(exc))
    lowest = min(rates, key=lambda r: (r.actual_charge, r.provider)) if rates else None
    selected_id = return_request.selected_rate_id or (lowest.pk if lowest else None)

    return render(request, 'store/return/select_partner.html', {
        'return_request': return_request,
        'order': return_request.order,
        'rates': rates,
        'lowest_rate': lowest,
        'selected_rate_id': selected_id,
    })


@login_required
def return_payment(request, return_id):
    """Pay the return shipping charge through the existing Cashfree gateway."""
    return_request = _customer_return(request, return_id)
    if return_request.payment_status == 'paid':
        return redirect('return_detail', return_id=return_request.return_id)
    if not return_request.selected_rate_id:
        messages.warning(request, 'Please select a delivery partner first.')
        return redirect('return_select_partner', return_id=return_request.return_id)

    if request.method == 'POST':
        try:
            link, in_progress = return_service.start_return_payment(return_request, request)
            if in_progress:
                messages.info(
                    request,
                    'A return payment is already being processed. Please wait a moment '
                    'before starting another payment.',
                )
                return redirect('return_detail', return_id=return_request.return_id)
            return redirect(link)
        except return_service.ReturnWorkflowError as exc:
            messages.error(request, str(exc))

    return render(request, 'store/return/payment.html', {
        'return_request': return_request,
        'order': return_request.order,
    })


@login_required
@require_POST
def retry_return_payment(request, return_id):
    return_request = _customer_return(request, return_id)
    if return_request.payment_status == 'paid':
        return redirect('return_detail', return_id=return_request.return_id)
    return redirect('return_payment', return_id=return_request.return_id)


@login_required
def return_payment_checkout(request, return_id):
    """Open the Cashfree hosted checkout for a return-shipping payment."""
    return_request = _customer_return(request, return_id)
    if return_request.payment_status == 'paid':
        return redirect('return_detail', return_id=return_request.return_id)
    if not return_request.cashfree_payment_session_id:
        messages.error(
            request,
            'Your payment session has expired. Please start the payment again.',
        )
        return redirect('return_payment', return_id=return_request.return_id)

    callback_path = f'/returns/{return_request.return_id}/payment/callback/'
    return render(request, 'store/payment_checkout.html', {
        'return_request': return_request,
        'payment_session_id': return_request.cashfree_payment_session_id,
        'cashfree_mode': cashfree_service.checkout_mode(),
        'cancel_url': reverse('return_detail', args=[return_request.return_id]),
        'success_url': reverse(
            'return_payment_callback', args=[return_request.return_id]
        ),
        'has_return_url': bool(
            cashfree_service.build_callback_url(request, callback_path)
        ),
    })


@csrf_exempt
def return_payment_callback(request, return_id):
    """Browser return URL and Cashfree webhook for a return-shipping payment."""
    is_webhook = request.method == 'POST'
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    try:
        if return_request.payment_status != 'paid':
            verified, status = return_service.verify_return_payment(
                return_request, attempts=1 if is_webhook else 3
            )
            if not verified and status == 'verification_unavailable':
                logger.warning('Return payment verification unavailable for %s', return_id)
    except Exception as exc:
        logger.exception('Return payment callback failed for %s', return_id)
        if is_webhook:
            return JsonResponse({'status': 'error', 'reason': str(exc)[:200]})
        messages.error(request, 'We could not confirm your payment yet. Please try again shortly.')

    if is_webhook:
        return JsonResponse({'status': 'ok'})
    return redirect('return_detail', return_id=return_id)


@login_required
def return_detail(request, return_id):
    """Customer return tracking page with status history and reverse AWB."""
    return_request = _customer_return(request, return_id)
    if return_request.reverse_awb and not return_request.is_terminal:
        return_service.sync_return_tracking(return_request, user=request.user)
    return render(request, 'store/return/return_detail.html', {
        'return_request': return_request,
        'order': return_request.order,
        'timeline': return_request.history.all().order_by('created_at'),
        'status_flow': [
            {'code': code, 'label': label}
            for code, label in ReturnRequest.STATUS_CHOICES
            if code in return_service.STATUS_FLOW
        ],
        'current_step': return_service._status_index(return_request.status),
    })
