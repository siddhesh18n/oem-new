import math
import logging
import re
from django.db import transaction
from django.db.models import F, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Greatest
from django.db.models.functions import Coalesce
from django.utils import timezone
from .models import BranchStock, Store, StoreInventory, Order, TrackingHistory
from .inventory import get_or_create_inventory, issue_branch_stock, issue_stock

logger = logging.getLogger(__name__)


def haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate the great-circle distance between two points on Earth (in km)."""
    R = 6371.0
    try:
        lat1, lon1, lat2, lon2 = map(float, [lat1, lon1, lat2, lon2])
    except (TypeError, ValueError):
        return None
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def pincode_proximity(customer_pincode, store_pincode):
    """Simple pincode-based proximity score: same pincode → 0, same prefix → partial, else → far."""
    if not customer_pincode or not store_pincode:
        return None
    cp = str(customer_pincode).strip()
    sp = str(store_pincode).strip()
    if cp == sp:
        return 0
    common_prefix = 0
    for a, b in zip(cp, sp):
        if a == b:
            common_prefix += 1
        else:
            break
    return 6 - common_prefix


def _normalized_location(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').lower())


def _location_score(order, store, customer_lat, customer_lng):
    """Rank stores by proximity; lower is better."""
    distance = None
    if all(value is not None for value in (
        customer_lat, customer_lng, store.latitude, store.longitude
    )):
        distance = haversine_distance(
            customer_lat, customer_lng, store.latitude, store.longitude
        )

    if distance is None and order.shipping_zipcode and store.pincode:
        proximity = pincode_proximity(order.shipping_zipcode, store.pincode)
        if proximity is not None:
            # Keep the same "lower is nearer" ordering as haversine kilometres.
            distance = float(proximity) * 10

    score = float(distance) if distance is not None else 10000.0
    customer_state = _normalized_location(order.shipping_state)
    store_state = _normalized_location(store.state)
    customer_city = _normalized_location(order.shipping_city)
    store_city = _normalized_location(store.city)
    if customer_state and store_state:
        score += 0 if customer_state == store_state else 500
    if customer_city and store_city:
        score += 0 if customer_city == store_city else 100
    return score


def _mapped_variant_ids(variant_ids):
    """Variant IDs that have real store or branch inventory rows."""
    store_ids = set(
        StoreInventory.objects.filter(
            variant_id__in=variant_ids
        ).values_list('variant_id', flat=True)
    )
    branch_ids = set(
        BranchStock.objects.filter(
            variant_id__in=variant_ids
        ).values_list('variant_id', flat=True)
    )
    return store_ids | branch_ids


def _order_variant_requirements(order):
    """Group an order's items into per-variant required quantities."""
    items = list(order.items.select_related('variant', 'product').all())
    if not items or any(not item.variant_id for item in items):
        return None, None

    required_by_variant = {}
    items_by_variant = {}
    for item in items:
        required_by_variant[item.variant_id] = (
            required_by_variant.get(item.variant_id, 0) + item.quantity
        )
        items_by_variant[item.variant_id] = item
    return required_by_variant, items_by_variant


def _store_stock_snapshot(store, required_by_variant, items_by_variant, unmapped_ids):
    """Return the available stock held by one store for the given requirements."""
    branch_quantities = dict(
        BranchStock.objects.filter(
            branch__store=store,
            branch__is_active=True,
            variant_id__in=required_by_variant,
        ).values('variant_id').annotate(total=Sum('stock')).values_list(
            'variant_id', 'total'
        )
    )
    inventories = {
        row.variant_id: row
        for row in StoreInventory.objects.filter(
            store=store, variant_id__in=required_by_variant
        )
    }

    available = {}
    total_stock = 0
    min_stock = None
    oldest_created = None
    can_fulfill = True
    for variant_id, required_quantity in required_by_variant.items():
        inventory = inventories.get(variant_id)
        qty = inventory.saleable if inventory else 0
        qty += max(0, branch_quantities.get(variant_id) or 0)
        if variant_id in unmapped_ids:
            item = items_by_variant.get(variant_id)
            if item is not None and item.variant_id:
                qty += max(0, item.variant.stock or 0)
        available[variant_id] = qty
        total_stock += qty
        min_stock = qty if min_stock is None else min(min_stock, qty)
        if inventory and (
            oldest_created is None or inventory.created_at < oldest_created
        ):
            oldest_created = inventory.created_at
        if qty < required_quantity:
            can_fulfill = False

    return {
        'available': available,
        'total_stock': total_stock,
        'min_stock': min_stock or 0,
        'oldest_created': oldest_created or timezone.now(),
        'can_fulfill': can_fulfill,
    }


def get_store_fulfillment(order, store):
    """
    Describe how well a single store can fulfil an order.

    Returns the required and available quantity per variant, the missing
    quantity per variant, and whether the store has everything needed.
    """
    required_by_variant, items_by_variant = _order_variant_requirements(order)
    if not required_by_variant:
        return {
            'can_fulfill': False,
            'required': {},
            'available': {},
            'shortfalls': {},
            'total_stock': 0,
        }

    unmapped_ids = set(required_by_variant) - _mapped_variant_ids(required_by_variant)
    snapshot = _store_stock_snapshot(
        store, required_by_variant, items_by_variant, unmapped_ids
    )
    return {
        'can_fulfill': snapshot['can_fulfill'],
        'required': required_by_variant,
        'available': snapshot['available'],
        'shortfalls': {
            variant_id: max(0, quantity - snapshot['available'].get(variant_id, 0))
            for variant_id, quantity in required_by_variant.items()
        },
        'total_stock': snapshot['total_stock'],
    }


def get_store_availability(order, stores=None):
    """
    Return fulfilment details for every store, best candidate first.

    The first entry with can_fulfill=True is the store that
    find_best_store_for_order() would pick.
    """
    required_by_variant, items_by_variant = _order_variant_requirements(order)
    if stores is None:
        stores = Store.objects.filter(is_active=True)
    stores = list(stores)
    customer_lat = getattr(order, 'customer_latitude', None)
    customer_lng = getattr(order, 'customer_longitude', None)

    if not required_by_variant:
        return [
            {
                'store': store,
                'can_fulfill': False,
                'required': {},
                'available': {},
                'shortfalls': {},
                'total_stock': 0,
                'location_score': 10000.0,
            }
            for store in stores
        ]

    unmapped_ids = set(required_by_variant) - _mapped_variant_ids(required_by_variant)
    availability = []
    for store in stores:
        snapshot = _store_stock_snapshot(
            store, required_by_variant, items_by_variant, unmapped_ids
        )
        availability.append({
            'store': store,
            'can_fulfill': snapshot['can_fulfill'],
            'required': required_by_variant,
            'available': snapshot['available'],
            'shortfalls': {
                variant_id: max(0, quantity - snapshot['available'].get(variant_id, 0))
                for variant_id, quantity in required_by_variant.items()
            },
            'total_stock': snapshot['total_stock'],
            'location_score': _location_score(
                order, store, customer_lat, customer_lng
            ),
        })

    availability.sort(key=lambda entry: (
        not entry['can_fulfill'],
        entry['location_score'],
        -entry['total_stock'],
    ))
    return availability


def find_best_store_for_order(order):
    """
    Pick the best store that can actually fulfil the order.

    Ranking priority:
    1. Available saleable inventory (store + active branch stock) for every item
    2. Location proximity (coordinates, else pincode, then city/state)
    3. Highest total available stock, then deepest per-variant stock
    4. Oldest inventory row (first in, first out)

    Returns (Store or None, bool has_full_stock). A store is only returned when
    every ordered variant is available, so orders are never left "assigned" to
    a store that cannot ship them.
    """
    required_by_variant, items_by_variant = _order_variant_requirements(order)
    if not required_by_variant:
        return None, False

    # Catalog imports can leave ProductVariant.stock filled in without creating
    # any StoreInventory row. Only use that mirror as stock when the variant has
    # no mapped inventory anywhere, so it is never counted twice.
    unmapped_ids = set(required_by_variant) - _mapped_variant_ids(required_by_variant)

    customer_lat = getattr(order, 'customer_latitude', None)
    customer_lng = getattr(order, 'customer_longitude', None)
    candidates = []

    for store in Store.objects.filter(is_active=True):
        snapshot = _store_stock_snapshot(
            store, required_by_variant, items_by_variant, unmapped_ids
        )
        if not snapshot['can_fulfill']:
            continue

        candidates.append({
            'store': store,
            'total_stock': snapshot['total_stock'],
            'min_stock': snapshot['min_stock'],
            'oldest_created': snapshot['oldest_created'],
            'location_score': _location_score(
                order, store, customer_lat, customer_lng
            ),
        })

    if not candidates:
        return None, False

    candidates.sort(key=lambda c: (
        c['location_score'],
        -c['total_stock'],
        -c['min_stock'],
        c['oldest_created'],
    ))
    return candidates[0]['store'], True


@transaction.atomic
def allocate_order_to_store(order, store=None):
    """
    Allocate an order to a store:
    - If store is provided, assign to that store
    - Otherwise find best store
    - Reduce inventory from the allocated store
    - Create tracking history entry
    """
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if order.status in ('cancelled', 'returned'):
        raise ValueError(
            f'Order {order.order_number} is {order.status} and cannot be allocated.'
        )
    if order.assigned_store_id and order.allocated_at and not order.is_backorder:
        if store and store.pk != order.assigned_store_id:
            raise ValueError(
                f'Order {order.order_number} is already allocated. '
                'Release its current allocation before selecting another store.'
            )
        return order.assigned_store, True

    if store is not None and not store.is_active:
        raise ValueError(f'Store {store.store_id} is inactive and cannot receive orders.')

    # Always re-rank, including orders that were provisionally assigned a store
    # at checkout. That store may have sold out before payment was confirmed.
    if store is None:
        store, can_fulfill = find_best_store_for_order(order)

    if store is None:
        order.is_backorder = True
        order.status = 'pending'
        order.assigned_store = None
        order.allocated_at = None
        order.save(update_fields=['is_backorder', 'status', 'assigned_store', 'allocated_at'])
        TrackingHistory.objects.create(
            order=order,
            status='backorder',
            location='',
            remarks='No store available with stock. Order marked as backorder.',
        )
        logger.info('Order %s: No store found — marked as backorder', order.order_number)
        return None, False

    items = list(order.items.select_related('variant', 'product').all())
    required_by_variant = {}
    can_fulfill = bool(items)
    for item in items:
        if not item.variant_id:
            can_fulfill = False
            continue
        required_by_variant[item.variant_id] = (
            required_by_variant.get(item.variant_id, 0) + item.quantity
        )

    # Some catalog imports populate ProductVariant.stock without creating any
    # StoreInventory/BranchStock row. Seed that unassigned total into the
    # selected store so it can be issued through the normal path. Only do this
    # when the variant has no inventory rows anywhere, otherwise the mirror
    # would be counted a second time.
    items_by_variant = {item.variant_id: item for item in items if item.variant_id}
    mapped_ids = _mapped_variant_ids(required_by_variant)
    for variant_id in required_by_variant:
        if variant_id in mapped_ids:
            continue
        item = items_by_variant.get(variant_id)
        fallback_stock = max(0, (item.variant.stock or 0) if item and item.variant else 0)
        if fallback_stock <= 0:
            continue
        inventory = get_or_create_inventory(store, item.product, item.variant)
        # get_or_create_inventory starts the row at 0, which the post_save
        # signal mirrors back to ProductVariant.stock. Set the real quantity
        # afterwards so the mirror keeps the imported stock value.
        inventory.quantity = fallback_stock
        inventory.save(update_fields=['quantity', 'updated_at'])
        inventory.refresh_from_db()

    inventory_by_variant = {
        row.variant_id: row
        for row in StoreInventory.objects.select_for_update().filter(
            store=store,
            variant_id__in=required_by_variant,
        )
    }
    branch_stock_by_variant = dict(
        BranchStock.objects.filter(
            branch__store=store,
            variant_id__in=required_by_variant,
        ).values('variant_id').annotate(total=Sum('stock')).values_list(
            'variant_id', 'total'
        )
    )
    for variant_id, quantity in required_by_variant.items():
        inventory = inventory_by_variant.get(variant_id)
        available = (inventory.saleable if inventory else 0)
        available += branch_stock_by_variant.get(variant_id, 0)
        if available < quantity:
            can_fulfill = False
            break

    if can_fulfill:
        items_by_variant = {item.variant_id: item for item in items if item.variant_id}
        for variant_id, quantity in required_by_variant.items():
            item = items_by_variant[variant_id]
            inventory = inventory_by_variant.get(variant_id)
            store_quantity = min(inventory.saleable, quantity) if inventory else 0
            if store_quantity:
                issue_stock(
                    store,
                    item.product,
                    store_quantity,
                    item.variant,
                    stock_type='sale',
                    reference_type='order',
                    reference_id=order.order_number,
                    note='Stock issued when order was allocated to this store.',
                    require_available=True,
                )
            remaining = quantity - store_quantity
            if remaining:
                branch_rows = BranchStock.objects.select_for_update().filter(
                    branch__store=store,
                    variant_id=variant_id,
                    stock__gt=0,
                ).select_related('branch').order_by('branch_id', 'pk')
                for branch_stock in branch_rows:
                    branch_quantity = min(branch_stock.stock, remaining)
                    issue_branch_stock(
                        branch_stock,
                        branch_quantity,
                        item.product,
                        item.variant,
                        store,
                        reference_id=order.order_number,
                    )
                    remaining -= branch_quantity
                    if not remaining:
                        break

    if not can_fulfill:
        # Never leave a half-allocation: an order without stock stays visible
        # to the allocation UI so it can be retried when inventory arrives.
        logger.info(
            'Order %s: Store %s does not have enough available stock; no inventory issued',
            order.order_number,
            store.store_id,
        )
        order.reassigned_from = order.reassigned_from or order.assigned_store
        order.assigned_store = None
        order.allocated_at = None
        order.status = 'pending'
        order.is_backorder = True
        order.save(update_fields=[
            'reassigned_from', 'assigned_store', 'allocated_at',
            'status', 'is_backorder',
        ])
        TrackingHistory.objects.create(
            order=order,
            status='backorder',
            location=f"{store.city}, {store.state}",
            remarks=(
                f"Store {store.store_id} could not fulfil the order; "
                'left unassigned for reallocation.'
            ),
        )
        return None, False

    order.assigned_store = store
    order.allocated_at = timezone.now()
    order.status = 'allocated'
    order.is_backorder = False
    order.save(update_fields=['assigned_store', 'allocated_at', 'status', 'is_backorder'])

    TrackingHistory.objects.create(
        order=order,
        status='allocated',
        location=f"{store.city}, {store.state}",
        remarks=f"Order allocated to {store.manager_name} ({store.store_id})",
    )

    logger.info('Order %s allocated to store %s', order.order_number, store.store_id)

    # Send order notification to the store
    try:
        from .services.email_service import send_store_notification_email
        send_store_notification_email(order)
    except Exception as e:
        logger.error('Failed to send store notification for order %s: %s', order.order_number, str(e))

    return store, can_fulfill


def get_store_inventory_for_variant(variant):
    """Get inventory summary for a variant across all stores."""
    return StoreInventory.objects.filter(variant=variant).select_related('store').order_by('-quantity')


def get_low_stock_alerts(threshold=5):
    """Get variants with low stock across all stores."""
    branch_stock = BranchStock.objects.filter(
        branch__store_id=OuterRef('store_id'),
        variant_id=OuterRef('variant_id'),
    ).values('variant_id').annotate(total=Sum('stock')).values('total')[:1]
    return StoreInventory.objects.annotate(
        branch_quantity=Coalesce(
            Subquery(branch_stock, output_field=IntegerField()),
            Value(0),
        ),
        saleable_stock=Greatest(
            F('quantity') + F('branch_quantity') - F('reserved') - F('damaged') - F('in_transit'),
            Value(0),
            output_field=IntegerField(),
        )
    ).filter(
        saleable_stock__gt=0,
        saleable_stock__lte=threshold,
    ).select_related('store', 'variant__product', 'variant__color', 'variant__size')


def get_orders_per_store(from_date=None, to_date=None):
    """Get order count and revenue per store."""
    qs = Order.objects.filter(assigned_store__isnull=False)
    if from_date:
        qs = qs.filter(created_at__gte=from_date)
    if to_date:
        qs = qs.filter(created_at__lte=to_date)
    from django.db.models import Count, Sum
    return qs.values('assigned_store__manager_name', 'assigned_store__store_id').annotate(
        order_count=Count('id'),
        total_revenue=Sum('total_amount'),
    ).order_by('-order_count')


def get_total_store_inventory(variant):
    """Get total available stock for a variant across all active stores."""
    store_total = StoreInventory.objects.filter(
        variant=variant,
        store__is_active=True
    ).aggregate(
        total=Sum(
            Greatest(
                F('quantity') - F('reserved') - F('damaged') - F('in_transit'),
                Value(0),
                output_field=IntegerField(),
            )
        )
    )['total'] or 0
    branch_total = BranchStock.objects.filter(
        variant=variant,
        branch__store__is_active=True,
    ).aggregate(total=Sum('stock'))['total'] or 0
    return store_total + branch_total
