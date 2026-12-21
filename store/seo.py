import json
from urllib.parse import urlparse, urlunparse
from django.urls import reverse
from django.conf import settings


def clean_canonical_url(request):
    """Return a clean canonical URL stripped of tracking query params."""
    path = request.path
    if request.resolver_match and request.resolver_match.url_name in (
        'product_list', 'search_results',
    ):
        allowed = {'q', 'main_category', 'category', 'brand', 'gender',
                   'min_price', 'max_price', 'size', 'color', 'sort', 'page'}
        current = request.GET.copy()
        cleaned = {k: v for k, v in current.items() if k in allowed}
        qs = '&'.join(f'{k}={v}' for k, v in cleaned.items())
        full = request.build_absolute_uri(path)
        if qs:
            return f'{full}?{qs}'
        return full
    return request.build_absolute_uri(path)


def _base(request):
    """Shortcut to derive base URL from request."""
    if request:
        return request.build_absolute_uri('/').rstrip('/')
    return getattr(settings, 'BASE_URL', '') or 'https://owneatmart.shop'


def build_website_schema(base_url=None):
    """WebSite schema with SitelinksSearchBox."""
    url = base_url or getattr(settings, 'BASE_URL', '') or 'https://owneatmart.shop'
    return {
        '@context': 'https://schema.org',
        '@type': 'WebSite',
        'name': 'OWNEATMART',
        'url': url,
        'potentialAction': {
            '@type': 'SearchAction',
            'target': {
                '@type': 'EntryPoint',
                'urlTemplate': url + '/search/?q={search_term_string}',
            },
            'query-input': 'required name=search_term_string',
        },
    }


def _contact_bits():
    """Only publish contact details that are really configured."""
    phone = getattr(settings, 'STORE_PHONE', '')
    city = getattr(settings, 'STORE_CITY', '')
    sameas = [u for u in (getattr(settings, 'STORE_INSTAGRAM', ''), getattr(settings, 'STORE_FACEBOOK', '')) if u]
    return phone, city, sameas


def build_organization_schema(base_url=None):
    """Organization schema."""
    url = base_url or getattr(settings, 'BASE_URL', '') or 'https://owneatmart.shop'
    phone, city, sameas = _contact_bits()
    data = {
        '@context': 'https://schema.org',
        '@type': 'Organization',
        'name': getattr(settings, 'STORE_NAME', 'OWNEATMART'),
        'url': url,
        'logo': url + '/static/images/owneatmart-logo.svg',
    }
    if phone:
        data['contactPoint'] = {'@type': 'ContactPoint', 'telephone': phone, 'contactType': 'customer service'}
    if city:
        data['address'] = {'@type': 'PostalAddress', 'addressLocality': city, 'addressCountry': 'IN'}
    if sameas:
        data['sameAs'] = sameas
    return data


def build_store_schema(base_url=None):
    """Online store schema (homepage). No ratings, price ranges or payment claims are invented."""
    url = base_url or getattr(settings, 'BASE_URL', '') or 'https://owneatmart.shop'
    phone, city, _ = _contact_bits()
    data = {
        '@context': 'https://schema.org',
        '@type': 'OnlineStore',
        'name': getattr(settings, 'STORE_NAME', 'OWNEATMART'),
        'url': url,
        'description': 'Online store for dry fruits and nuts.',
        'currenciesAccepted': 'INR',
        'image': url + '/static/images/owneatmart-logo.svg',
    }
    if phone:
        data['telephone'] = phone
    if city:
        data['address'] = {'@type': 'PostalAddress', 'addressLocality': city, 'addressCountry': 'IN'}
    return data


def build_breadcrumb_schema(items):
    """
    items: list of dicts with {'name': ..., 'url': ...} in order.
    Returns JSON-LD dict for BreadcrumbList.
    """
    return {
        '@context': 'https://schema.org',
        '@type': 'BreadcrumbList',
        'itemListElement': [
            {
                '@type': 'ListItem',
                'position': i + 1,
                'name': item['name'],
                'item': item['url'],
            }
            for i, item in enumerate(items)
        ],
    }


def build_product_schema(product, request=None):
    """Product schema from a product model instance with prefetched variants."""
    base_url = _base(request)
    product_url = base_url + reverse('product_detail', kwargs={'product_id': product.id})

    variants = list(product.variants.filter(is_active=True).select_related('color', 'size')[:50])
    prices = [v.price for v in variants]
    min_price = min(prices) if prices else product.price
    max_price = max(prices) if prices else product.price
    mrp_values = [v.mrp for v in variants]
    max_mrp = max(mrp_values) if mrp_values else product.mrp

    offers = []
    for v in variants[:10]:
        if v.stock > 0:
            offers.append({
                '@type': 'Offer',
                'name': f"{v.color.name if v.color else ''} {v.size.name if v.size else ''}".strip(),
                'price': str(v.price),
                'priceCurrency': 'INR',
                'availability': 'https://schema.org/InStock' if v.stock > 0 else 'https://schema.org/OutOfStock',
                'sku': v.sku,
            })

    schema = {
        '@context': 'https://schema.org',
        '@type': 'Product',
        'name': product.name,
        'description': (product.meta_description or product.description or '')[:500],
        'sku': product.sku or '',
        'brand': {
            '@type': 'Brand',
            'name': product.brand_ref.name if product.brand_ref else '',
        },
        'image': product.primary_image or '',
        'offers': {
            '@type': 'AggregateOffer',
            'lowPrice': str(min_price),
            'highPrice': str(max_price),
            'priceCurrency': 'INR',
            'offerCount': len(offers),
            'offers': offers[:5],
        },
        'url': product_url,
    }

    if product.category:
        schema['category'] = product.category.name

    return schema


def build_item_list_schema(products, name='Product list', request=None):
    """ItemList schema. products is a list of dicts with 'id', 'name' keys."""
    base_url = _base(request)
    items = []
    for i, p in enumerate(products[:30]):
        items.append({
            '@type': 'ListItem',
            'position': i + 1,
            'url': base_url + reverse('product_detail', kwargs={'product_id': p['id']}),
            'name': p['name'],
        })

    return {
        '@context': 'https://schema.org',
        '@type': 'ItemList',
        'name': name,
        'itemListElement': items,
    }


def build_brand_schema(brand, request=None):
    """Brand schema."""
    base_url = _base(request)
    brand_url = base_url + reverse('brand_detail', kwargs={'slug': brand.slug})

    return {
        '@context': 'https://schema.org',
        '@type': 'Brand',
        'name': brand.name,
        'description': (brand.meta_description or brand.description or '')[:500],
        'url': brand_url,
        'logo': brand.logo.url if brand.logo else '',
    }


def to_json_ld(schema_dict):
    """Convert a schema dict to a JSON string."""
    return json.dumps(schema_dict, indent=2, default=str)
