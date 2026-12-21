"""Admin dashboard for monitoring and managing the full return lifecycle."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .admin_dashboard_views import _admin_context, is_admin
from .models import ReturnRequest
from .services import return_service
from .services.return_shipping import ReturnShippingError


@login_required
@user_passes_test(is_admin)
def return_list(request):
    query = (request.GET.get('q') or '').strip()
    status = (request.GET.get('status') or '').strip()
    returns = ReturnRequest.objects.select_related(
        'order', 'order__assigned_store', 'user', 'selected_rate'
    ).prefetch_related('items__order_item')
    if query:
        returns = returns.filter(
            Q(return_id__icontains=query)
            | Q(order__order_number__icontains=query)
            | Q(user__email__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(reverse_awb__icontains=query)
        )
    if status:
        returns = returns.filter(status=status)
    returns = returns.order_by('-created_at')
    ctx = _admin_context('returns', status or 'all')
    ctx.update({
        'returns': returns,
        'status_choices': ReturnRequest.STATUS_CHOICES,
        'current_status': status,
        'query': query,
    })
    return render(request, 'store/admin_dashboard/returns.html', ctx)


@login_required
@user_passes_test(is_admin)
def return_detail(request, return_id):
    return_request = get_object_or_404(
        ReturnRequest.objects.select_related(
            'order', 'user', 'order__assigned_store', 'selected_rate'
        ).prefetch_related(
            'items__order_item__product', 'partner_rates', 'history',
            'payment_transactions',
        ),
        return_id=return_id,
    )
    ctx = _admin_context('returns', return_request.status)
    ctx.update({
        'return_request': return_request,
        'order': return_request.order,
        'rates': return_request.partner_rates.all(),
        'transactions': return_request.payment_transactions.all(),
        'history': return_request.history.all().order_by('created_at'),
        'status_choices': ReturnRequest.STATUS_CHOICES,
    })
    return render(request, 'store/admin_dashboard/return_detail.html', ctx)


@login_required
@user_passes_test(is_admin)
@require_POST
def refresh_rates(request, return_id):
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    try:
        return_service.refresh_return_quotes(return_request)
        messages.success(request, 'Live partner rates refreshed.')
    except (ReturnShippingError, return_service.ReturnWorkflowError) as exc:
        messages.error(request, str(exc))
    return redirect('adm_return_detail', return_id=return_id)


@login_required
@user_passes_test(is_admin)
@require_POST
def sync_tracking(request, return_id):
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    try:
        return_service.sync_return_tracking(return_request, user=request.user)
        messages.success(request, 'Reverse pickup tracking synced.')
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect('adm_return_detail', return_id=return_id)


@login_required
@user_passes_test(is_admin)
@require_POST
def retry_booking(request, return_id):
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    try:
        return_service.retry_reverse_booking(return_request, user=request.user)
        messages.success(
            request, f'Reverse pickup booked. AWB: {return_request.reverse_awb}'
        )
    except (ReturnShippingError, return_service.ReturnWorkflowError) as exc:
        messages.error(request, str(exc))
    return redirect('adm_return_detail', return_id=return_id)


@login_required
@user_passes_test(is_admin)
@require_POST
def update_status(request, return_id):
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    try:
        return_service.admin_update_status(
            return_request,
            request.POST.get('status', ''),
            note=request.POST.get('note', ''),
            user=request.user,
            qc_notes=request.POST.get('qc_notes', ''),
            rejection_reason=request.POST.get('rejection_reason', ''),
            refund_reference=request.POST.get('refund_reference', ''),
        )
        messages.success(request, f'Return {return_id} updated.')
    except return_service.ReturnWorkflowError as exc:
        messages.error(request, str(exc))
    return redirect('adm_return_detail', return_id=return_id)


@login_required
@user_passes_test(is_admin)
@require_POST
def mark_pickup(request, return_id):
    return_request = get_object_or_404(ReturnRequest, return_id=return_id)
    return_service.mark_pickup_confirmed(
        return_request, note=request.POST.get('note', ''), user=request.user
    )
    messages.success(request, 'Pickup confirmation email sent to the customer.')
    return redirect('adm_return_detail', return_id=return_id)
