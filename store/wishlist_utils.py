from .models import Wishlist


def wishlist_queryset(user):
    """Wishlist rows for a user whose product still exists and is active."""
    if not user or not user.is_authenticated:
        return Wishlist.objects.none()
    return (
        Wishlist.objects.filter(user=user, product__is_active=True)
        .select_related('product')
        .order_by('-added_date', '-id')
    )


def wishlist_items(user):
    """Wishlist rows for a user, one row per product (defensive de-duplication)."""
    seen = set()
    items = []
    for item in wishlist_queryset(user):
        if item.product_id in seen:
            continue
        seen.add(item.product_id)
        items.append(item)
    return items


def wishlist_count(user):
    """Number of distinct active products in a user's wishlist.

    Uses the same conditions as wishlist_items() so the header badge can never
    show a larger number than the wishlist page actually renders.
    """
    if not user or not user.is_authenticated:
        return 0
    return (
        Wishlist.objects.filter(user=user, product__is_active=True)
        .values('product_id')
        .distinct()
        .count()
    )
