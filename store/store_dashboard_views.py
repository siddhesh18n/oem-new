from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import F, IntegerField, OuterRef, Q, Count, Subquery, Sum, Value, Prefetch
from django.db.models.functions import Coalesce
from .models import (
    BranchStock,
    Order,
    OrderItem,
    Product,
    ProductVariant,
    Store,
    StoreInventory,
    TrackingHistory,
)
from .store_access import (
    STORE_ORDER_BLOCKED_STATUSES,
    store_next_statuses,
    store_status_actions,
    store_status_choices,
)

def _ctx(active_sub=None):
    return {'active_sub': active_sub}


def _get_store(user):
    try:
        return user.store
    except Store.DoesNotExist:
        return None


@login_required
def home(request):
    store = _get_store(request.user)
    if not store:
        messages.error(request, 'No store associated with this account.')
        return redirect('admin_login')

    orders_qs = Order.objects.filter(assigned_store=store)

    from django.db.models import Count
    status_count_dict = dict(
        orders_qs.values('status').annotate(count=Count('id')).values_list('status', 'count')
    )
    status_labels = []
    for s, label in Order.STATUS_CHOICES:
        status_labels.append({'key': s, 'label': label, 'count': status_count_dict.get(s, 0)})

    inv_count = StoreInventory.objects.filter(store=store).count()
    branch_stock = BranchStock.objects.filter(
        branch__store=store,
        variant_id=OuterRef('variant_id'),
    ).values('variant_id').annotate(total=Sum('stock')).values('total')[:1]
    inventory_status = StoreInventory.objects.filter(store=store).annotate(
        branch_quantity=Coalesce(
            Subquery(branch_stock, output_field=IntegerField()),
            Value(0, output_field=IntegerField()),
        ),
        saleable_stock=(
            F('quantity') + F('branch_quantity')
            - F('reserved') - F('damaged') - F('in_transit')
        ),
    )
    low_stock = inventory_status.filter(
        saleable_stock__gt=0,
        saleable_stock__lte=5,
    ).count()
    out_of_stock = inventory_status.filter(saleable_stock__lte=0).count()

    recent_orders = orders_qs.select_related('user').prefetch_related('items__product').order_by('-created_at')[:5]

    ctx = _ctx('home')
    ctx.update({
        'store': store,
        'status_counts': {s['key']: s['count'] for s in status_labels},
        'status_labels': status_labels,
        'total_orders': orders_qs.count(),
        'inv_count': inv_count,
        'low_stock': low_stock,
        'out_of_stock': out_of_stock,
        'recent_orders': recent_orders,
    })
    return render(request, 'store/store_dashboard/home.html', ctx)


@login_required
def orders(request):
    store = _get_store(request.user)
    if not store:
        messages.error(request, 'No store associated with this account.')
        return redirect('admin_login')

    status_filter = request.GET.get('status', '')

    qs = Order.objects.filter(assigned_store=store).select_related('user').prefetch_related(
        'items__product', 'items__variant__color', 'items__variant__size'
    ).order_by('-created_at')

    if status_filter:
        qs = qs.filter(status=status_filter)

    if request.method == 'POST' and request.GET.get('action') == 'update_status':
        order_id = request.POST.get('order_id')
        new_status = (request.POST.get('status') or '').strip()
        if order_id and new_status:
            order = get_object_or_404(Order, id=order_id, assigned_store=store)
            if order.is_backorder:
                messages.error(
                    request,
                    f'Order #{order.order_number} is a backorder and cannot be processed yet.',
                )
            elif order.allocated_at is None:
                messages.error(
                    request,
                    f'Order #{order.order_number} has not been allocated stock yet.',
                )
            elif order.status in STORE_ORDER_BLOCKED_STATUSES:
                messages.error(
                    request,
                    f'Order #{order.order_number} is {order.get_status_display().lower()} '
                    'and can no longer be processed here.',
                )
            elif new_status in STORE_ORDER_BLOCKED_STATUSES:
                messages.error(
                    request,
                    'Store accounts cannot cancel or return orders. '
                    'Please contact an administrator.',
                )
            elif new_status not in store_next_statuses(order):
                messages.error(
                    request,
                    f'Order #{order.order_number} cannot move from '
                    f'{order.get_status_display()} to that status.',
                )
            else:
                from django.db import transaction

                with transaction.atomic():
                    order.status = new_status
                    update_fields = ['status', 'updated_at']
                    shipping_map = {
                        'shipped': 'shipment_created',
                        'out_for_delivery': 'out_for_delivery',
                        'delivered': 'delivered',
                    }
                    if new_status in shipping_map:
                        order.shipping_status = shipping_map[new_status]
                        update_fields.append('shipping_status')
                    order.save(update_fields=update_fields)
                    TrackingHistory.objects.create(
                        order=order,
                        status=new_status,
                        location=store.store_code or store.store_id,
                        remarks=(
                            'Status updated from the store dashboard. '
                            'Stock was already issued during allocation.'
                        ),
                    )
                messages.success(
                    request,
                    f'Order #{order.order_number} updated to '
                    f'{dict(Order.STATUS_CHOICES).get(new_status, new_status)}.',
                )
        return redirect('store_dashboard_orders')

    for order in qs:
        order.store_actions = store_status_actions(order)
        order.store_can_process = bool(order.store_actions)

    ctx = _ctx('orders')
    ctx.update({
        'store': store,
        'orders': qs,
        'status_filter': status_filter,
        'status_options': store_status_choices(),
    })
    return render(request, 'store/store_dashboard/orders.html', ctx)


@login_required
def order_detail(request, order_id):
    store = _get_store(request.user)
    if not store:
        messages.error(request, 'No store associated with this account.')
        return redirect('admin_login')

    order = get_object_or_404(
        Order.objects.prefetch_related('items__product', 'items__variant__color', 'items__variant__size'),
        id=order_id, assigned_store=store,
    )

    if request.method == 'POST':
        new_status = (request.POST.get('status') or '').strip()
        if order.is_backorder:
            messages.error(
                request,
                f'Order #{order.order_number} is a backorder and cannot be processed yet.',
            )
        elif order.allocated_at is None:
            messages.error(
                request,
                f'Order #{order.order_number} has not been allocated stock yet.',
            )
        elif order.status in STORE_ORDER_BLOCKED_STATUSES:
            messages.error(
                request,
                f'Order #{order.order_number} is {order.get_status_display().lower()} '
                'and can no longer be processed here.',
            )
        elif new_status in STORE_ORDER_BLOCKED_STATUSES:
            messages.error(
                request,
                'Store accounts cannot cancel or return orders. '
                'Please contact an administrator.',
            )
        elif new_status not in store_next_statuses(order):
            messages.error(
                request,
                f'Order #{order.order_number} cannot move from '
                f'{order.get_status_display()} to that status.',
            )
        else:
            from django.db import transaction

            with transaction.atomic():
                order.status = new_status
                update_fields = ['status', 'updated_at']
                shipping_map = {
                    'shipped': 'shipment_created',
                    'out_for_delivery': 'out_for_delivery',
                    'delivered': 'delivered',
                }
                if new_status in shipping_map:
                    order.shipping_status = shipping_map[new_status]
                    update_fields.append('shipping_status')
                order.save(update_fields=update_fields)
                TrackingHistory.objects.create(
                    order=order,
                    status=new_status,
                    location=store.store_code or store.store_id,
                    remarks=(
                        'Status updated from the store dashboard. '
                        'Stock was already issued during allocation.'
                    ),
                )
            messages.success(
                request,
                f'Order #{order.order_number} updated to '
                f'{dict(Order.STATUS_CHOICES).get(new_status, new_status)}.',
            )
        return redirect('store_dashboard_order_detail', order_id=order.id)

    order.store_actions = store_status_actions(order)
    order.store_can_process = bool(order.store_actions)
    ctx = _ctx('orders')
    ctx.update({
        'store': store,
        'order': order,
    })
    return render(request, 'store/store_dashboard/order_detail.html', ctx)


@login_required
def inventory(request):
    store = _get_store(request.user)
    if not store:
        messages.error(request, 'No store associated with this account.')
        return redirect('admin_login')

    q = request.GET.get('q', '')
    branch_stock = BranchStock.objects.filter(
        branch__store=store,
        variant_id=OuterRef('variant_id'),
    ).values('variant_id').annotate(total=Sum('stock')).values('total')[:1]
    inv_items = StoreInventory.objects.filter(store=store).select_related(
        'variant__product', 'variant__color', 'variant__size', 'color', 'size'
    ).annotate(
        branch_quantity=Coalesce(
            Subquery(branch_stock, output_field=IntegerField()),
            Value(0, output_field=IntegerField()),
        ),
        total_quantity=F('quantity') + F('branch_quantity'),
    ).order_by('sku')

    if q:
        inv_items = inv_items.filter(
            Q(sku__icontains=q) | Q(variant__barcode__icontains=q) | Q(variant__product__name__icontains=q)
        )

    ctx = _ctx('inventory')
    ctx.update({
        'store': store,
        'inventory': inv_items,
        'q': q,
    })
    return render(request, 'store/store_dashboard/inventory.html', ctx)


@login_required
def barcode_search(request):
    store = _get_store(request.user)
    if not store:
        messages.error(request, 'No store associated with this account.')
        return redirect('admin_login')

    result = None
    barcode = ''
    if request.method == 'POST':
        barcode = request.POST.get('barcode', '').strip()
        variant = ProductVariant.objects.filter(barcode=barcode).select_related('product', 'color', 'size').first()
        if variant:
            si = StoreInventory.objects.filter(store=store, variant=variant).first()
            result = {
                'found': True,
                'variant': variant,
                'quantity': (
                    (si.quantity if si else 0)
                    + (
                        BranchStock.objects.filter(
                            branch__store=store,
                            variant=variant,
                        ).aggregate(total=Sum('stock'))['total'] or 0
                    )
                ),
            }
        else:
            result = {'found': False}

    ctx = _ctx('barcode')
    ctx.update({'result': result, 'barcode': barcode, 'store': store})
    return render(request, 'store/store_dashboard/barcode_search.html', ctx)
