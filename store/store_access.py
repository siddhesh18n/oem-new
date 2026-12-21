from django.db.models import Q
from django.urls import reverse

from .models import Store, UserStoreAccess


SELECTED_STORE_SESSION_KEY = 'selected_store_id'

# Store accounts may move an order forward through fulfilment, but they must
# never cancel or return it. Cancellation and returns need stock handling that
# only the admin dashboard performs, so they are blocked server-side here.
STORE_ORDER_TRANSITIONS = {
    'pending': ('processing',),
    'confirmed': ('processing',),
    'allocated': ('processing', 'packed'),
    'processing': ('packed',),
    'packed': ('shipped',),
    'shipped': ('out_for_delivery',),
    'out_for_delivery': ('delivered',),
}

STORE_ORDER_STATUS_LABELS = {
    'pending': 'Pending',
    'confirmed': 'Confirmed',
    'allocated': 'Allocated',
    'processing': 'Processing',
    'packed': 'Packed',
    'shipped': 'Shipped',
    'out_for_delivery': 'Out for Delivery',
    'delivered': 'Delivered',
    'cancelled': 'Cancelled',
    'returned': 'Returned',
}

STORE_ORDER_BLOCKED_STATUSES = frozenset({'cancelled', 'returned'})

STORE_ORDER_FILTER_STATUSES = tuple(
    value for value in STORE_ORDER_STATUS_LABELS
    if value not in STORE_ORDER_BLOCKED_STATUSES
)


def store_next_statuses(order):
    """Return the statuses a store may move this order to.

    ``allocated_at`` proves that allocation issued the stock. Without it,
    processing the order would skip the stock deduction entirely.
    """
    if order.is_backorder or order.allocated_at is None:
        return ()
    return STORE_ORDER_TRANSITIONS.get(order.status, ())


def store_status_actions(order):
    """Template-friendly list of allowed store status transitions."""
    return [
        {'value': status, 'label': STORE_ORDER_STATUS_LABELS[status]}
        for status in store_next_statuses(order)
    ]


def store_status_choices():
    """Order status choices that should be offered to store accounts."""
    return [
        (value, STORE_ORDER_STATUS_LABELS[value])
        for value in STORE_ORDER_FILTER_STATUSES
    ]


def is_store_scoped_user(user):
    if not user.is_authenticated:
        return False
    return (
        UserStoreAccess.objects.filter(user=user).exists()
        or Store.objects.filter(user=user).exists()
    )


def is_global_store_admin(user):
    return user.is_superuser or (
        user.is_staff and not is_store_scoped_user(user)
    )


def authorized_stores(user):
    if not user.is_authenticated or not user.is_active:
        return Store.objects.none()
    if is_global_store_admin(user):
        return Store.objects.filter(is_active=True)

    has_access_records = UserStoreAccess.objects.filter(user=user).exists()
    access_store_ids = UserStoreAccess.objects.filter(
        user=user,
        is_active=True,
        store__is_active=True,
    ).values_list('store_id', flat=True)
    stores = Store.objects.filter(is_active=True).filter(
        Q(pk__in=access_store_ids)
    )
    if not has_access_records:
        stores = stores | Store.objects.filter(user=user, is_active=True)
    return stores.distinct()


def set_selected_store(request, store):
    request.session[SELECTED_STORE_SESSION_KEY] = store.pk


def selected_store(request):
    stores = authorized_stores(request.user)
    selected_id = request.session.get(SELECTED_STORE_SESSION_KEY)
    if selected_id is not None:
        store = stores.filter(pk=selected_id).first()
        if store is not None:
            return store
        request.session.pop(SELECTED_STORE_SESSION_KEY, None)

    if stores.count() == 1:
        store = stores.first()
        set_selected_store(request, store)
        return store
    return None


def store_login_redirect(user):
    if is_store_scoped_user(user):
        return reverse('rbac_select_store')
    return reverse('home')
