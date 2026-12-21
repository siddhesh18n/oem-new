import logging
from django.shortcuts import get_object_or_404
from django.db.models import F, IntegerField, OuterRef, Q, Count, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly, AllowAny
from rest_framework.response import Response
from .models import BranchStock, Store, StoreInventory, Order, OrderItem, Shipment, TrackingHistory, ProductVariant
from .serializers import (
    StoreSerializer, StoreInventorySerializer, StoreInventoryUpdateSerializer,
    OrderSerializer, OrderAllocateSerializer, ShipmentSerializer, ShipmentUpdateSerializer,
)
from .allocation import allocate_order_to_store, get_low_stock_alerts, get_orders_per_store

logger = logging.getLogger(__name__)


# ── Store Inventory APIs ──────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_store_list(request):
    stores = Store.objects.filter(is_active=True).order_by('manager_name')
    serializer = StoreSerializer(stores, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_store_inventory(request, store_id=None):
    branch_stock = BranchStock.objects.filter(
        branch__store_id=OuterRef('store_id'),
        variant_id=OuterRef('variant_id'),
    ).values('variant_id').annotate(total=Sum('stock')).values('total')[:1]
    qs = StoreInventory.objects.select_related(
        'store', 'variant__product', 'variant__color', 'variant__size', 'color', 'size'
    ).annotate(
        branch_quantity=Coalesce(
            Subquery(branch_stock, output_field=IntegerField()),
            Value(0, output_field=IntegerField()),
        )
    )
    if store_id:
        qs = qs.filter(store_id=store_id)

    sku = request.GET.get('sku')
    if sku:
        qs = qs.filter(sku__icontains=sku)

    product = request.GET.get('product')
    if product:
        qs = qs.filter(variant__product__name__icontains=product)

    low_stock = request.GET.get('low_stock')
    if low_stock:
        qs = qs.annotate(
            saleable_stock=(
                F('quantity') + F('branch_quantity')
                - F('reserved') - F('damaged') - F('in_transit')
            )
        ).filter(
            saleable_stock__lte=int(low_stock)
        )

    qs = qs.order_by('-quantity')
    serializer = StoreInventorySerializer(qs, many=True)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_update_store_inventory(request):
    serializer = StoreInventoryUpdateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    store_id = serializer.validated_data['store_id']
    variant_id = serializer.validated_data['variant_id']
    quantity = serializer.validated_data['quantity']

    store = get_object_or_404(Store, id=store_id)
    variant = get_object_or_404(ProductVariant, id=variant_id)

    created = not StoreInventory.objects.filter(
        store=store,
        variant=variant,
    ).exists()
    from .inventory import adjust_stock
    inv = adjust_stock(
        store,
        variant.product,
        quantity,
        variant,
        reason='physical_count',
        note='Updated through the store inventory API.',
        user=request.user,
    )

    return Response(
        StoreInventorySerializer(inv).data,
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(['GET'])
@permission_classes([IsAuthenticatedOrReadOnly])
def api_low_stock_alerts(request):
    threshold = int(request.GET.get('threshold', 5))
    qs = get_low_stock_alerts(threshold)
    serializer = StoreInventorySerializer(qs, many=True)
    return Response({
        'threshold': threshold,
        'count': qs.count(),
        'results': serializer.data,
    })


# ── Order Allocation API ─────────────────────────────────────────────────

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_allocate_order(request):
    serializer = OrderAllocateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    order = get_object_or_404(Order, id=serializer.validated_data['order_id'])
    store_id = serializer.validated_data.get('store_id')

    store = None
    if store_id:
        store = get_object_or_404(Store, id=store_id)

    try:
        allocated_store, can_fulfill = allocate_order_to_store(order, store)
    except ValueError as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    if allocated_store is None:
        return Response({
            'order_id': order.id,
            'order_number': order.order_number,
            'status': 'backorder',
            'message': 'No store available. Order marked as backorder.',
        }, status=status.HTTP_200_OK)

    return Response({
        'order_id': order.id,
        'order_number': order.order_number,
        'status': order.status,
        'allocated_store': allocated_store.manager_name,
        'store_id': allocated_store.id,
        'can_fulfill': can_fulfill,
        'message': f'Order allocated to {allocated_store.manager_name}',
    })


# ── Order Tracking API ───────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([AllowAny])
def api_track_order(request, order_number):
    order = get_object_or_404(Order, order_number=order_number)
    serializer = OrderSerializer(order)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_user_orders(request):
    orders = Order.objects.filter(user=request.user).prefetch_related(
        'items__product', 'items__variant',
        'tracking_history', 'shipments'
    ).order_by('-created_at')
    serializer = OrderSerializer(orders, many=True)
    return Response(serializer.data)


# ── Shipment Update API ──────────────────────────────────────────────────

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_create_shipment(request, order_id):
    order = get_object_or_404(Order, id=order_id)

    shipment = Shipment.objects.create(
        order=order,
        shipment_id=request.data.get('shipment_id', ''),
        awb_code=request.data.get('awb_code', ''),
        courier_name=request.data.get('courier_name', ''),
        tracking_number=request.data.get('tracking_number', ''),
        status=request.data.get('status', 'pending'),
    )

    # Update order fields
    if shipment.awb_code:
        order.awb_code = shipment.awb_code
    if shipment.courier_name:
        order.courier_name = shipment.courier_name
    if shipment.tracking_number:
        order.tracking_number = shipment.tracking_number
    if shipment.status:
        status_map = {
            'pending': 'shipment_created',
            'picked': 'picked_up',
            'in_transit': 'in_transit',
            'out_for_delivery': 'out_for_delivery',
            'delivered': 'delivered',
            'failed': 'rto',
            'rto': 'rto',
        }
        order.shipping_status = status_map.get(shipment.status, '')
    order.save(update_fields=['awb_code', 'courier_name', 'tracking_number', 'shipping_status'])

    TrackingHistory.objects.create(
        order=order,
        status=f'shipment_{shipment.status}',
        location='',
        remarks=f'Shipment created via API. Courier: {shipment.courier_name}, AWB: {shipment.awb_code}',
    )

    serializer = ShipmentSerializer(shipment)
    return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def api_update_shipment(request, shipment_id):
    shipment = get_object_or_404(Shipment, id=shipment_id)
    serializer = ShipmentUpdateSerializer(data=request.data, partial=True)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    for attr, value in serializer.validated_data.items():
        setattr(shipment, attr, value)
    shipment.save()

    # Sync status back to order
    order = shipment.order
    status_map = {
        'pending': 'shipment_created',
        'picked': 'picked_up',
        'in_transit': 'in_transit',
        'out_for_delivery': 'out_for_delivery',
        'delivered': 'delivered',
        'failed': 'rto',
        'rto': 'rto',
    }
    new_shipping_status = status_map.get(shipment.status, '')
    if new_shipping_status:
        order.shipping_status = new_shipping_status
        if shipment.status == 'delivered':
            order.status = 'delivered'
        order.save(update_fields=['shipping_status', 'status'])

    TrackingHistory.objects.create(
        order=order,
        status=f'shipment_{shipment.status}',
        location='',
        remarks=f'Shipment status updated to {shipment.get_status_display()}',
    )

    return Response(ShipmentSerializer(shipment).data)


# ── Dashboard Report APIs ────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_dashboard_reports(request):
    from_date = request.GET.get('from_date')
    to_date = request.GET.get('to_date')

    orders_per_store = get_orders_per_store(from_date, to_date)

    total_orders = Order.objects.count()
    pending_allocations = Order.objects.filter(status='pending', assigned_store__isnull=True).count()
    delivered = Order.objects.filter(status='delivered').count()
    returns = Order.objects.filter(status='returned').count()
    backorders = Order.objects.filter(is_backorder=True).count()

    return Response({
        'total_orders': total_orders,
        'pending_allocations': pending_allocations,
        'delivered_orders': delivered,
        'returns': returns,
        'backorders': backorders,
        'orders_per_store': list(orders_per_store),
    })
