import json

from django import template
from django.utils.html import format_html
from store.models import Product, Cart
from store.wishlist_utils import wishlist_count as get_user_wishlist_count

register = template.Library()


@register.filter
def currency(value):
    """Format value as INR currency"""
    try:
        return f'₹{float(value):,.2f}'
    except (ValueError, TypeError):
        return '₹0.00'


@register.filter
def multiply(value, arg):
    """Multiply value by arg"""
    try:
        return float(value) * float(arg)
    except (ValueError, TypeError):
        return 0


@register.filter
def subtract(value, arg):
    """Subtract arg from value"""
    try:
        return float(value) - float(arg)
    except (ValueError, TypeError):
        return 0


@register.filter
def divide(value, arg):
    """Divide value by arg"""
    try:
        if float(arg) == 0:
            return 0
        return float(value) / float(arg)
    except (ValueError, TypeError):
        return 0


@register.filter
def percentage(value, arg):
    """Calculate percentage"""
    try:
        if float(arg) == 0:
            return 0
        return int((float(value) / float(arg)) * 100)
    except (ValueError, TypeError):
        return 0


@register.filter
def range_filter(value):
    """Convert integer to range for iteration"""
    try:
        return range(int(value))
    except (ValueError, TypeError):
        return range(0)


@register.simple_tag
def product_stock_badge(product):
    """Generate stock level badge"""
    stock = product.total_variant_stock
    if stock == 0:
        return format_html('<span class="badge bg-danger">Out of Stock</span>')
    if stock <= 5:
        return format_html('<span class="badge bg-warning text-dark">Only {} left</span>', stock)
    return format_html('<span class="badge bg-success">In Stock</span>')


@register.simple_tag
def color_swatch(color, size=24):
    """Generate a color swatch HTML"""
    return format_html(
        '<span style="display:inline-block;width:{}px;height:{}px;border-radius:50%;background:{};border:2px solid #ddd;vertical-align:middle;"></span>',
        size, size, color.hex_code if hasattr(color, 'hex_code') else '#000'
    )


@register.simple_tag
def cart_count(user):
    """Get cart item count for user"""
    if user.is_authenticated:
        return Cart.objects.filter(user=user, status__in=['active', 'abandoned']).count()
    return 0


@register.simple_tag
def wishlist_count(user):
    """Get wishlist item count for user"""
    return get_user_wishlist_count(user)


@register.filter
def has_variants(product):
    """Check if product has active variants"""
    return product.variants.filter(is_active=True).exists()


@register.filter
def available_colors(product):
    """Get available colors for product"""
    return product.available_colors


@register.filter
def available_sizes(product):
    """Get available sizes for product"""
    return product.available_sizes


@register.filter
def get_item(dictionary, key):
    """Get an item from a dictionary by key"""
    return dictionary.get(key, [])


@register.filter
def get_attr(obj, attr):
    """Safely get an attribute or dict key from an object.
    Returns '' only when the key/attr is missing or None;
    preserves falsy-but-valid values like 0, False, Decimal('0')."""
    try:
        if isinstance(obj, dict):
            result = obj.get(attr)
        else:
            result = getattr(obj, attr, None)
        return '' if result is None else result
    except (TypeError, AttributeError):
        return ''


@register.filter(is_safe=True)
def to_json(value):
    """Serialize a Python object to a JSON string."""
    return json.dumps(value, indent=2, default=str)
