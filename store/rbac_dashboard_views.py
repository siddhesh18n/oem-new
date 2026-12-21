import csv
import json
import re
from datetime import date
from decimal import Decimal
from functools import wraps
from io import StringIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_POST
from openpyxl import Workbook

from . import admin_dashboard_views
from .models import BranchStock, Order, ProductVariant, StoreInventory, TrackingHistory
from .services.shiprocket import (
    ShiprocketError,
    ShiprocketPermissionError,
    process_shipment,
    sync_tracking_status,
)
from .store_access import (
    STORE_ORDER_BLOCKED_STATUSES,
    authorized_stores,
    is_global_store_admin,
    is_store_scoped_user,
    selected_store,
    set_selected_store,
    store_next_statuses,
    store_status_actions,
)


def _denied(request, message='You do not have an active store permission for this page.'):
    return render(
        request,
        'store/store_access/denied.html',
        {'message': message},
        status=403,
    )


def _with_store(admin_view=None):
    def decorate(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(request, *args, **kwargs):
            if admin_view and is_global_store_admin(request.user):
                return admin_view(request, *args, **kwargs)
            if not (is_store_scoped_user(request.user) or request.user.is_superuser):
                return _denied(request)

            store = selected_store(request)
            if store is None:
                if authorized_stores(request.user).exists():
                    return redirect('rbac_select_store')
                return _denied(request)
            response = view_func(request, store, *args, **kwargs)
            if hasattr(response, 'context_data'):
                response.context_data['can_switch_store'] = (
                    authorized_stores(request.user).count() > 1
                )
            return response

        return wrapped

    return decorate


@login_required
def select_store(request):
    stores = authorized_stores(request.user)
    if not stores.exists():
        return _denied(request, 'No active store access is assigned to this account.')
    if stores.count() == 1:
        set_selected_store(request, stores.first())
        return redirect('rbac_orders')

    if request.method == 'POST':
        store = get_object_or_404(stores, pk=request.POST.get('store_id'))
        set_selected_store(request, store)
        return redirect('rbac_orders')

    return render(request, 'store/store_access/select_store.html', {'stores': stores})


def _date_filters(request):
    start_value = request.GET.get('start_date', '').strip()
    end_value = request.GET.get('end_date', '').strip()
    try:
        start_date = date.fromisoformat(start_value) if start_value else None
        end_date = date.fromisoformat(end_value) if end_value else None
    except ValueError:
        return None, None, 'Enter valid start and end dates.'
    if (start_value and start_date is None) or (end_value and end_date is None):
        return None, None, 'Enter valid start and end dates.'
    if start_date and end_date and start_date > end_date:
        return None, None, 'The start date must be on or before the end date.'
    return start_date, end_date, ''


def _apply_dates(queryset, start_date, end_date):
    if start_date:
        queryset = queryset.filter(created_at__date__gte=start_date)
    if end_date:
        queryset = queryset.filter(created_at__date__lte=end_date)
    return queryset


def _sales_rows(store, start_date=None, end_date=None):
    orders = Order.objects.filter(assigned_store=store).exclude(status='cancelled')
    orders = _apply_dates(orders, start_date, end_date).prefetch_related(
        'items__product',
        'items__variant',
    ).order_by('created_at', 'pk')
    rows = []
    for order in orders:
        order_date = timezone.localtime(order.created_at).date()
        returned = order.status == 'returned'
        for item in order.items.all():
            amount = item.price * item.quantity
            rows.append({
                'order_id': order.pk,
                'order_number': order.order_number,
                'order_date': order_date,
                'store_name': store.manager_name,
                'store_code': store.store_code or store.store_id,
                'sku': item.sku or (item.variant.sku if item.variant else '') or item.product.sku or '',
                'product_name': item.product.name,
                'quantity': item.quantity,
                'sales_amount': amount,
                'discount': item.discount_amount,
                'tax': item.tax_amount,
                'return_amount': amount if returned else Decimal('0.00'),
                'net_sales': amount - (amount if returned else Decimal('0.00')),
            })
    return rows


def _stock_rows(store):
    inventory = {
        item.variant_id: item
        for item in StoreInventory.objects.filter(store=store).select_related(
            'variant__product',
            'variant__product__brand_ref',
            'variant__product__sub_category',
            'variant__color',
            'variant__size',
            'color',
            'size',
        )
    }
    branch_quantities = dict(
        BranchStock.objects.filter(
            branch__store=store,
            branch__is_active=True,
        ).values('variant_id').annotate(total=Sum('stock')).values_list(
            'variant_id', 'total'
        )
    )
    variant_ids = set(inventory) | set(branch_quantities)
    variants = ProductVariant.objects.filter(pk__in=variant_ids).select_related(
        'product__brand_ref',
        'product__sub_category',
        'color',
        'size',
    )

    rows = []
    for variant in variants:
        item = inventory.get(variant.pk)
        central_quantity = item.quantity if item else 0
        branch_quantity = branch_quantities.get(variant.pk) or 0
        reserved = item.reserved if item else 0
        damaged = item.damaged if item else 0
        in_transit = item.in_transit if item else 0
        quantity = central_quantity + branch_quantity
        rows.append({
            'variant_id': variant.pk,
            'store_name': store.manager_name,
            'store_code': store.store_code or store.store_id,
            'sku': (item.sku if item else '') or variant.sku,
            'product_name': variant.product.name,
            'brand': variant.product.brand_ref.name if variant.product.brand_ref else '',
            'category': (
                variant.product.sub_category.name
                if variant.product.sub_category else ''
            ),
            'size': (
                item.size.name if item and item.size
                else variant.size.name if variant.size else ''
            ),
            'color': (
                item.color.name if item and item.color
                else variant.color.name if variant.color else ''
            ),
            'store_quantity': central_quantity,
            'quantity': quantity,
            'available': max(0, quantity - reserved - damaged - in_transit),
            'reserved': reserved,
            'damaged': damaged,
            'in_transit': in_transit,
            'branch_stock': branch_quantity,
        })
    return sorted(rows, key=lambda row: (row['sku'], row['product_name']))


@_with_store(admin_dashboard_views.order_list)
def orders(request, store, status=None):
    queryset = Order.objects.filter(assigned_store=store).select_related(
        'user',
        'assigned_store',
    ).prefetch_related('items__product', 'items__variant__color', 'items__variant__size')

    status = status or request.GET.get('status', 'all')
    status_groups = {
        'all': None,
        'pending': ['pending', 'confirmed'],
        'in_progress': ['allocated', 'packed', 'shipped', 'out_for_delivery', 'processing'],
        'completed': ['delivered'],
        'cancelled': ['cancelled'],
    }
    if status not in status_groups:
        status = 'all'
    if status_groups[status]:
        queryset = queryset.filter(status__in=status_groups[status])

    query = request.GET.get('q', '').strip()
    if query:
        queryset = queryset.filter(order_number__icontains=query)
    orders_list = list(queryset.order_by('-created_at'))
    for order in orders_list:
        order.store_actions = store_status_actions(order)
        order.store_can_process = bool(order.store_actions)
    sales_rows = _sales_rows(store)
    stock_rows = _stock_rows(store)
    return render(request, 'store/store_access/orders.html', {
        'store': store,
        'orders': orders_list,
        'status': status,
        'status_labels': [
            ('all', 'All'),
            ('pending', 'Pending'),
            ('in_progress', 'In progress'),
            ('completed', 'Completed'),
            ('cancelled', 'Cancelled'),
        ],
        'query': query,
        'total': len(orders_list),
        'sales_total': sum(
            (row['sales_amount'] for row in sales_rows),
            Decimal('0.00'),
        ),
        'return_total': sum(
            (row['return_amount'] for row in sales_rows),
            Decimal('0.00'),
        ),
        'net_sales': sum(
            (row['net_sales'] for row in sales_rows),
            Decimal('0.00'),
        ),
        'available_stock': sum(row['available'] for row in stock_rows),
    })


def _orders_redirect(request):
    status = request.POST.get('status_filter', 'all')
    if status not in {'all', 'pending', 'in_progress', 'completed', 'cancelled'}:
        status = 'all'
    if status == 'all':
        url = reverse('rbac_orders')
    else:
        url = reverse('rbac_orders_status', args=[status])
    query = request.POST.get('q', '').strip()
    if query:
        url = f'{url}?{urlencode({"q": query})}'
    return redirect(url)


@_with_store()
@require_POST
def order_status_update(request, store, order_id):
    """Move an order forward through store fulfilment without touching stock.

    Allocation already issued the stock, so status processing must never
    deduct again. Cancellation and returns stay admin-only because they need
    stock restoration / reallocation.
    """
    order = get_object_or_404(Order, pk=order_id, assigned_store=store)
    new_status = (request.POST.get('status') or '').strip()
    allowed = store_next_statuses(order)

    if order.is_backorder:
        messages.error(
            request,
            f'Order #{order.order_number} is a backorder and cannot be processed '
            'until an administrator allocates stock.',
        )
    elif order.allocated_at is None:
        messages.error(
            request,
            f'Order #{order.order_number} has not been allocated stock yet. '
            'An administrator must allocate it before the store can process it.',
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
            'Please contact an administrator to cancel or return this order.',
        )
    elif new_status not in allowed:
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

    return _orders_redirect(request)


def _order_redirect(order):
    return redirect('rbac_order_detail', order_id=order.pk)


def _set_order_packed(order, remarks):
    """Mark an order packed after Shiprocket booked it, without touching stock."""
    update_fields = ['updated_at']
    if order.status not in ('packed', 'shipped', 'out_for_delivery', 'delivered'):
        order.status = 'packed'
        update_fields.append('status')
    order.save(update_fields=update_fields)
    TrackingHistory.objects.create(
        order=order,
        status='packed',
        location=order.assigned_store.store_code or order.assigned_store.store_id,
        remarks=remarks,
    )


@_with_store(admin_dashboard_views.order_detail)
@require_GET
def order_detail(request, store, order_id):
    """Show one of this store's orders with store-safe fulfilment actions."""
    order = get_object_or_404(
        Order.objects.select_related('user', 'assigned_store').prefetch_related(
            'items__product',
            'items__variant__color',
            'items__variant__size',
            'tracking_history',
        ),
        pk=order_id,
        assigned_store=store,
    )
    try:
        shiprocket_data = json.loads(order.shiprocket_response or '{}')
    except (TypeError, ValueError):
        shiprocket_data = {}

    blocked = (
        order.status in STORE_ORDER_BLOCKED_STATUSES
        or order.shipping_status == 'cancelled'
    )
    ready_for_shipment = (
        not blocked
        and not order.is_backorder
        and order.allocated_at is not None
        and order.status in ('pending', 'confirmed', 'allocated', 'processing', 'packed')
    )
    return render(request, 'store/store_access/order_detail.html', {
        'store': store,
        'active_page': 'orders',
        'order': order,
        'manifest_url': shiprocket_data.get('manifest_url', ''),
        'tracking_history': order.tracking_history.all(),
        'store_actions': store_status_actions(order),
        'can_create_shipment': (
            ready_for_shipment
            and not order.shiprocket_order_id
            and not order.shipment_id
        ),
        'can_retry_shipment': (
            ready_for_shipment
            and bool(order.shiprocket_order_id)
            and not order.awb_code
        ),
        'can_sync_tracking': bool(order.shipment_id or order.awb_code),
        'shipping_blocked': blocked,
    })


@_with_store(admin_dashboard_views.create_shiprocket_shipment)
@require_POST
def order_create_shipment(request, store, order_id):
    """Book this store's order in Shiprocket with the store pickup and cheapest courier."""
    order = get_object_or_404(Order, pk=order_id, assigned_store=store)

    if order.status in STORE_ORDER_BLOCKED_STATUSES or order.shipping_status == 'cancelled':
        messages.error(
            request,
            f'Order #{order.order_number} is cancelled or returned and cannot be shipped.',
        )
    elif order.is_backorder or order.allocated_at is None:
        messages.error(
            request,
            f'Order #{order.order_number} has not been allocated stock yet. '
            'An administrator must allocate it before the store can ship it.',
        )
    elif order.shiprocket_order_id or order.shipment_id:
        messages.error(
            request,
            f'Order #{order.order_number} already has a Shiprocket shipment.',
        )
    elif order.status not in ('pending', 'confirmed', 'allocated', 'processing', 'packed'):
        messages.error(
            request,
            f'Order #{order.order_number} is already '
            f'{order.get_status_display().lower()} and cannot be shipped again.',
        )
    else:
        try:
            process_shipment(order)
            _set_order_packed(
                order,
                'Order packed and shipment created through Shiprocket from the store dashboard.',
            )
            messages.success(
                request,
                f'Shipment created for #{order.order_number}. '
                f'AWB: {order.awb_code}, Courier: {order.courier_name}',
            )
        except ShiprocketPermissionError:
            messages.error(
                request,
                'Shiprocket API user is not configured or lacks order creation permission. '
                'Please contact an administrator.',
            )
        except Exception as exc:
            messages.error(
                request,
                f'Shipment creation failed for #{order.order_number}: {exc}',
            )

    return _order_redirect(order)


@_with_store(admin_dashboard_views.retry_shiprocket_shipment)
@require_POST
def order_retry_shipment(request, store, order_id):
    """Resume courier assignment for an order whose Shiprocket order already exists."""
    order = get_object_or_404(Order, pk=order_id, assigned_store=store)

    if order.status in STORE_ORDER_BLOCKED_STATUSES or order.shipping_status == 'cancelled':
        messages.error(
            request,
            f'Order #{order.order_number} is cancelled or returned and cannot be shipped.',
        )
    elif not order.shiprocket_order_id or order.awb_code:
        messages.error(
            request,
            f'Order #{order.order_number} is not waiting for courier assignment.',
        )
    else:
        try:
            process_shipment(order)
            _set_order_packed(
                order,
                'Courier assigned and shipment processing resumed through Shiprocket '
                'from the store dashboard.',
            )
            messages.success(
                request,
                f'Courier assigned for #{order.order_number}. '
                f'AWB: {order.awb_code}, Courier: {order.courier_name}',
            )
        except ShiprocketError as exc:
            messages.error(
                request,
                f'Courier assignment failed for #{order.order_number}: {exc}',
            )

    return _order_redirect(order)


@_with_store(admin_dashboard_views.sync_shiprocket_tracking)
@require_POST
def order_sync_tracking(request, store, order_id):
    """Fetch the latest Shiprocket tracking for this store's order."""
    order = get_object_or_404(Order, pk=order_id, assigned_store=store)

    if not order.awb_code and not order.shipment_id:
        messages.error(
            request,
            f'Order #{order.order_number} has no Shiprocket shipment to track yet.',
        )
    else:
        try:
            data = sync_tracking_status(order)
            if data:
                messages.success(
                    request,
                    f'Tracking synced for #{order.order_number}. '
                    f'Status: {order.get_shipping_status_display()}',
                )
            else:
                messages.error(
                    request,
                    f'No tracking data found for #{order.order_number}.',
                )
        except ShiprocketPermissionError:
            messages.error(
                request,
                'Shiprocket API user is not configured or lacks tracking permission. '
                'Please contact an administrator.',
            )
        except Exception as exc:
            messages.error(
                request,
                f'Tracking sync failed for #{order.order_number}: {exc}',
            )

    return _order_redirect(order)


@_with_store(admin_dashboard_views.product_list)
def products(request, store):
    rows = _stock_rows(store)
    query = request.GET.get('q', '').strip().casefold()
    if query:
        rows = [
            row for row in rows
            if query in row['sku'].casefold() or query in row['product_name'].casefold()
        ]
    return render(request, 'store/store_access/products.html', {
        'store': store,
        'stock_rows': rows,
        'total_stock': sum(row['quantity'] for row in rows),
        'available_stock': sum(row['available'] for row in rows),
        'query': request.GET.get('q', ''),
    })


@_with_store(admin_dashboard_views.reports)
def reports(request, store):
    start_date, end_date, error = _date_filters(request)
    rows = _sales_rows(store, start_date, end_date) if not error else []
    orders = Order.objects.filter(assigned_store=store).exclude(status='cancelled')
    if not error:
        orders = _apply_dates(orders, start_date, end_date)
    return render(request, 'store/store_access/reports.html', {
        'store': store,
        'start_date': request.GET.get('start_date', ''),
        'end_date': request.GET.get('end_date', ''),
        'date_error': error,
        'sales_rows': rows,
        'order_count': orders.count() if not error else 0,
        'sales_total': sum((row['sales_amount'] for row in rows), Decimal('0.00')),
        'return_total': sum((row['return_amount'] for row in rows), Decimal('0.00')),
        'net_sales': sum((row['net_sales'] for row in rows), Decimal('0.00')),
    })


def _export_response(request, store, headers, rows, base_name):
    export_format = request.GET.get('format', 'xlsx').lower()
    if export_format not in {'csv', 'xlsx'}:
        return HttpResponseBadRequest('Unsupported export format. Choose csv or xlsx.')

    filename_code = re.sub(r'[^A-Za-z0-9_-]+', '_', store.store_code or store.store_id)
    filename = f'{filename_code}_{base_name}_{timezone.localdate():%Y-%m-%d}'
    if export_format == 'csv':
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([
                "'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')) else value
                for value in row
            ])
        response = HttpResponse(output.getvalue(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{filename}.csv"'
        return response

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('Report')
    sheet.append(headers)
    for row in rows:
        cells = []
        for value in row:
            if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')):
                value = "'" + value
            cells.append(value)
        sheet.append(cells)
    from io import BytesIO

    binary_output = BytesIO()
    workbook.save(binary_output)
    response = HttpResponse(
        binary_output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
    return response


@_with_store()
@require_GET
def sales_export(request, store):
    start_date, end_date, error = _date_filters(request)
    if error:
        return HttpResponseBadRequest(error)
    rows = _sales_rows(store, start_date, end_date)
    headers = [
        'Order ID', 'Order Number', 'Order Date', 'Store Name', 'Store Code',
        'SKU', 'Product Name', 'Quantity', 'Sales Amount', 'Discount',
        'Tax/GST', 'Return Amount', 'Net Sales',
    ]
    values = [[row[key] for key in (
        'order_id', 'order_number', 'order_date', 'store_name', 'store_code',
        'sku', 'product_name', 'quantity', 'sales_amount', 'discount', 'tax',
        'return_amount', 'net_sales',
    )] for row in rows]
    return _export_response(request, store, headers, values, 'Sales_Report')


@_with_store()
@require_GET
def stock_export(request, store):
    generated_at = timezone.localtime()
    rows = _stock_rows(store)
    headers = [
        'Store Name', 'Store Code', 'SKU', 'Product Name', 'Brand', 'Category',
        'Size', 'Color', 'Available Stock', 'Store Quantity', 'Total Quantity',
        'Reserved Stock', 'Damaged Stock', 'In Transit', 'Branch Stock', 'As Of',
    ]
    values = [[
        row['store_name'], row['store_code'], row['sku'], row['product_name'],
        row['brand'], row['category'], row['size'], row['color'],
        row['available'], row['store_quantity'], row['quantity'], row['reserved'],
        row['damaged'], row['in_transit'], row['branch_stock'],
        generated_at.strftime('%Y-%m-%d %H:%M:%S %Z'),
    ] for row in rows]
    return _export_response(request, store, headers, values, 'Stock_Report')
