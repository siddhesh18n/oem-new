from collections import OrderedDict
from django.db.models import Count, Q
from .models import Cart, MainCategory, Brand, Store
from .wishlist_utils import wishlist_count as get_user_wishlist_count
from .seo import build_website_schema, build_organization_schema, build_store_schema


def admin_locations(request):
    return {
        'ADMIN_STORES': Store.objects.filter(is_active=True),
    }


def seo_data(request):
    base_url = request.build_absolute_uri('/').rstrip('/')
    return {
        'seo_website_schema': build_website_schema(base_url),
        'seo_organization_schema': build_organization_schema(base_url),
        'seo_store_schema': build_store_schema(base_url),
    }


def cart_count(request):
    if request.user.is_authenticated:
        count = Cart.objects.filter(user=request.user, status__in=['active', 'abandoned']).count()
    else:
        count = 0
    return {'cart_count': count}


def wishlist_count(request):
    return {'wishlist_count': get_user_wishlist_count(request.user)}


def categories(request):
    cats = MainCategory.objects.filter(is_active=True).prefetch_related('subcategories')
    return {'categories': cats}


def gender_nav(request):
    """The Men/Women/Kids mega menu was removed for the dry-fruits store.

    Kept as a cheap no-op so no database queries run on every page.
    """
    return {'gender_nav_items': [], 'nav_categories': {}, 'nav_brands': {}}


def store_contact(request):
    """Contact details from settings (empty values are simply not shown)."""
    from django.conf import settings

    details = {
        'name': getattr(settings, 'STORE_NAME', 'OWNEATMART'),
        'phone': getattr(settings, 'STORE_PHONE', ''),
        'email': getattr(settings, 'STORE_EMAIL', ''),
        'address': getattr(settings, 'STORE_ADDRESS', ''),
        'hours': getattr(settings, 'STORE_HOURS', ''),
        'whatsapp': getattr(settings, 'STORE_WHATSAPP', ''),
        'instagram': getattr(settings, 'STORE_INSTAGRAM', ''),
        'facebook': getattr(settings, 'STORE_FACEBOOK', ''),
        'announcement': getattr(settings, 'STORE_ANNOUNCEMENT', ''),
    }
    details['has_any'] = any(details[k] for k in ('phone', 'email', 'address', 'hours'))
    details['has_social'] = any(details[k] for k in ('whatsapp', 'instagram', 'facebook'))
    return {'store_contact': details}
