import os
import json
import random
import re
import string
import logging
import threading
from collections import OrderedDict
from django.shortcuts import render, redirect, get_object_or_404
import requests

logger = logging.getLogger(__name__)
from django.urls import reverse
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash, get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.utils.http import (
    url_has_allowed_host_and_scheme,
    urlsafe_base64_encode,
    urlsafe_base64_decode,
)
from django.utils.encoding import force_bytes, force_str
from django.core.mail import EmailMultiAlternatives
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Min, Max, Prefetch, Count, Sum, Sum as DSum, Avg
from django.views.decorators.csrf import csrf_exempt
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from django.utils import timezone
import requests
import uuid
from django.conf import settings
import time
import json
from decimal import Decimal
from django.core.paginator import Paginator
from .models import *
from .forms import *
from .wishlist_utils import (
    wishlist_count as get_user_wishlist_count,
    wishlist_items as get_user_wishlist_items,
)
from .seo import (
    build_product_schema, build_breadcrumb_schema, build_item_list_schema,
    build_brand_schema, clean_canonical_url,
)
from .services import cashfree as cashfree_service
from .services.shiprocket import sync_tracking_status
from .services.twilio_otp import mask_phone_number, normalize_phone_number, send_otp_sms
from .signals import order_confirmed


def get_variant_effective_stock(variant):
    from .allocation import get_total_store_inventory
    from .models import StoreInventory
    store_stock = get_total_store_inventory(variant)
    has_store_inventory = StoreInventory.objects.filter(variant=variant).exists()
    return store_stock if has_store_inventory else variant.stock


def get_variants_store_stock_batch(variants):
    from .models import BranchStock, StoreInventory
    from django.db.models import F, IntegerField, Sum, Value
    from django.db.models.functions import Greatest
    variant_ids = [v.id for v in variants if v]
    if not variant_ids:
        return {}
    totals = StoreInventory.objects.filter(
        variant_id__in=variant_ids,
        store__is_active=True
    ).values('variant_id').annotate(
        total=Sum(
            Greatest(
                F('quantity') - F('reserved') - F('damaged') - F('in_transit'),
                Value(0),
                output_field=IntegerField(),
            )
        )
    )
    store_map = {t['variant_id']: t['total'] for t in totals}
    branch_totals = BranchStock.objects.filter(
        variant_id__in=variant_ids,
        branch__store__is_active=True,
    ).values('variant_id').annotate(total=Sum('stock'))
    for row in branch_totals:
        store_map[row['variant_id']] = (
            store_map.get(row['variant_id'], 0) + row['total']
        )
    result = {}
    for v in variants:
        if v:
            has_store_inv = v.id in store_map
            store_val = store_map.get(v.id, 0)
            result[v.id] = store_val if has_store_inv else v.stock
    return result


def get_product_images_for_color(product, color_id=None, color_name=''):
    """Return only images for the requested color, preserving gallery order."""
    product_images = list(product.variant_images.all())
    color_name = (color_name or '').strip().casefold()

    tagged_images = [
        image for image in product_images
        if image.color_id or (image.variant_id and image.variant.color_id)
    ]
    if color_id is not None or color_name:
        matching_images = []
        for image in product_images:
            image_color_id = image.color_id or (
                image.variant.color_id if image.variant_id else None
            )
            image_color_name = (
                image.color.name if image.color_id
                else image.variant.color.name
                if image.variant_id and image.variant.color_id
                else ''
            )
            matches_id = color_id is not None and image_color_id == color_id
            matches_name = color_name and image_color_name.casefold() == color_name
            if matches_id or matches_name:
                matching_images.append(image)

        urls = []
        seen = set()
        for image in matching_images:
            url = image.image.url if image.image else (image.image_url or '')
            url = url.strip()
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
        if urls:
            return urls

        for variant in product.variants.all():
            if color_id is not None and variant.color_id != color_id:
                continue
            if color_name and (
                not variant.color or variant.color.name.casefold() != color_name
            ):
                continue
            if variant.image:
                url = variant.image.url.strip()
                if url and url not in seen:
                    seen.add(url)
                    urls.append(url)
        if urls or tagged_images:
            return urls

    urls = []
    seen = set()
    if product.image:
        url = product.image.url.strip()
        if url:
            seen.add(url)
            urls.append(url)
    for index in range(1, 8):
        url = (getattr(product, f'image_url_{index}', '') or '').strip()
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    for url in (product.image_url or '').split('|'):
        url = url.strip()
        if url and url not in seen:
            seen.add(url)
            urls.append(url)

    if not tagged_images:
        for image in product_images:
            url = image.image.url if image.image else (image.image_url or '')
            url = url.strip()
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def is_admin(user):
    return user.is_staff


def resolve_color_hex(color_name, default='#cccccc'):
    if not color_name:
        return default
    try:
        color_obj = Color.objects.filter(name__iexact=color_name).first()
        if color_obj and color_obj.hex_code:
            return color_obj.hex_code
    except Exception:
        pass
    name_lower = color_name.strip().lower().replace(' ', '')
    css_colors = {
        'red': '#FF0000', 'blue': '#0000FF', 'green': '#008000', 'yellow': '#FFFF00',
        'black': '#000000', 'white': '#FFFFFF', 'gray': '#808080', 'grey': '#808080',
        'navy': '#000080', 'brown': '#8B4513', 'pink': '#FFC0CB', 'purple': '#800080',
        'orange': '#FFA500', 'gold': '#FFD700', 'silver': '#C0C0C0', 'maroon': '#800000',
        'teal': '#008080', 'violet': '#EE82EE', 'indigo': '#4B0082', 'magenta': '#FF00FF',
        'cyan': '#00FFFF', 'turquoise': '#40E0D0', 'lavender': '#E6E6FA', 'rose': '#FF007F',
        'champagne': '#F7E7CE', 'bronze': '#CD7F32', 'copper': '#B87333', 'pewter': '#899499',
        'ivory': '#FFFFF0', 'beige': '#F5F5DC', 'tan': '#D2B48C', 'khaki': '#C3B091',
    }
    return css_colors.get(name_lower, default)


def _category_q(category):
    cats = {
        'footwear': ['footwear', 'sneaker'],
        'apparel': ['apparel', 'clothing'],
    }
    names = cats.get(category, [category])
    name_q = Q()
    for n in names:
        name_q |= Q(sub_category__main_category__name__iexact=n)
    keyword_q = _keyword_q(category)
    return (Q(category_type=category) | name_q | keyword_q)


def _keyword_q(category):
    kw_map = {
        'footwear': ['shoe', 'sneaker', 'slide', 'sandal', 'boot', 'bobs', 'victori'],
        'apparel': ['tights', 'shirt', 't-shirt', 'tshirt', 'dress', 'jacket', 'jeans', 'hoodie', 'short', 'pant', 'top'],
    }
    kws = kw_map.get(category, [])
    q = Q()
    for kw in kws:
        q |= Q(name__icontains=kw)
    return q


def home(request):
    base_qs = Product.objects.filter(is_active=True).select_related(
        'brand_ref',
    ).prefetch_related(
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
        Prefetch('variant_images', queryset=ProductImage.objects.all()),
    )

    def build_items(products):
        items = []
        product_list = list(products)
        all_variants = []
        for p in product_list:
            all_variants.extend(p.variants.all())
        v_store_stock = get_variants_store_stock_batch(all_variants)
        for p in product_list:
            primary_image = p.primary_image

            colors = []
            seen_ids = set()
            for v in p.variants.all():
                if v.color and v.color_id not in seen_ids:
                    seen_ids.add(v.color_id)
                    colors.append({'name': v.color.name, 'hex': v.color.hex_code})
            if not colors and p.color:
                colors.append({'name': p.color, 'hex': resolve_color_hex(p.color)})

            prices = [v.price for v in p.variants.all()]
            mrps = [v.mrp for v in p.variants.all()]
            min_p = min(prices) if prices else p.price
            max_p = max(prices) if prices else p.price
            eff_mrp = max(mrps) if mrps else p.mrp
            disc = int(((float(eff_mrp) - float(min_p)) / float(eff_mrp)) * 100) if float(eff_mrp) > 0 else 0

            total_stock = sum(v_store_stock.get(v.id, v.stock) for v in p.variants.all())

            all_imgs = p.all_images
            hover_image = all_imgs[1] if len(all_imgs) > 1 else ''

            items.append({
                'id': p.id,
                'name': p.name,
                'article': p.article,
                'slug': p.slug,
                'brand': p.brand_ref.name if p.brand_ref else '',
                'min_price': min_p,
                'max_price': max_p if max_p != min_p else None,
                'effective_mrp': eff_mrp,
                'discount_percent': disc,
                'total_stock': total_stock,
                'primary_image': primary_image,
                'hover_image': hover_image,
                'colors': colors,
            })
        return items

    trending = build_items(base_qs.filter(featured=True)[:8])
    new_arrivals_footwear = build_items(base_qs.filter(_category_q('footwear')).order_by('-created_at')[:8])
    new_arrivals_apparel = build_items(base_qs.filter(_category_q('apparel')).order_by('-created_at')[:8])
    # Preserve the homepage product rail even for a catalogue that does not have
    # products tagged for one of the two tabs yet.
    if not new_arrivals_footwear:
        new_arrivals_footwear = build_items(base_qs.order_by('-created_at')[:8])
    if not new_arrivals_apparel:
        new_arrivals_apparel = build_items(base_qs.order_by('-created_at')[:8])
    best_sellers = build_items(base_qs.order_by('-created_at')[8:16])
    men_products = build_items(base_qs.filter(gender='men')[:8])
    women_products = build_items(base_qs.filter(gender='women')[:8])
    kids_products = build_items(base_qs.filter(gender='kids')[:8])

    top_brands = Brand.objects.filter(
        is_active=True,
    ).annotate(
        count=Count('products', filter=Q(products__is_active=True)),
    ).order_by('-count', 'name')[:8]

    top_categories = MainCategory.objects.filter(
        is_active=True,
    ).order_by('sort_order', 'name')[:6]

    all_products = build_items(base_qs.order_by('-created_at')[:20])
    home_banners = list(HomeBanner.objects.filter(is_active=True))

    hero_slides = []
    for banner in home_banners:
        if not banner.image:
            continue
        hero_slides.append({
            'image': banner.image.url,
            'mobile_image': banner.mobile_image.url if banner.mobile_image else banner.image.url,
            'url': banner.link_url or reverse('product_list'),
            'alt': banner.title or 'OWNEATMART campaign',
        })

    # The first banner uploaded in the admin (Home banners) is the hero background.
    # Product photos used as slider fallbacks below are NOT used as a background.
    hero_banner = hero_slides[0] if hero_slides else None

    # Keep the hero populated from the database even when no campaign banners
    # have been uploaded in the admin yet.
    if not hero_slides:
        for item in all_products:
            if not item['primary_image']:
                continue
            hero_slides.append({
                'image': item['primary_image'],
                'mobile_image': item['primary_image'],
                'url': reverse('product_detail', args=[item['id']]),
                'alt': item['name'],
            })
            if len(hero_slides) >= 4:
                break

    look_hotspot_positions = [
        (35, 16), (47, 16), (59, 16),
        (17, 27), (35, 27), (48, 27), (62, 27), (79, 27),
        (8, 39), (20, 39), (35, 39), (49, 39),
    ]
    look_products = [
        item for item in all_products if item['primary_image']
    ][:len(look_hotspot_positions)]
    for index, item in enumerate(look_products):
        x, y = look_hotspot_positions[index]
        item['hotspot_x'] = x
        item['hotspot_y'] = y

    look_main_image = next(
        (banner.image.url for banner in home_banners if banner.image), '',
    )
    if not look_main_image and look_products:
        look_main_image = look_products[0]['primary_image']
    elif not look_main_image and hero_slides:
        look_main_image = hero_slides[0]['image']

    hero_fallback_product = look_products[0] if look_products else None

    home_sections_before = HomeSection.objects.filter(is_active=True, position='before_products')
    home_sections_after = HomeSection.objects.filter(is_active=True, position='after_products')
    home_sections_bottom = HomeSection.objects.filter(is_active=True, position='bottom')

    return render(request, 'store/index.html', {
        'trending_products': trending,
        'new_arrivals_footwear': new_arrivals_footwear,
        'new_arrivals_apparel': new_arrivals_apparel,
        'best_sellers': best_sellers,
        'men_products': men_products,
        'women_products': women_products,
        'kids_products': kids_products,
        'top_brands': top_brands,
        'top_categories': top_categories,
        'all_products': all_products,
        'look_products': look_products,
        'look_main_image': look_main_image,
        'hero_fallback_product': hero_fallback_product,
        'hero_slides': hero_slides,
        'hero_banner': hero_banner,
        'home_banners': home_banners,
        'home_sections_before': home_sections_before,
        'home_sections_after': home_sections_after,
        'home_sections_bottom': home_sections_bottom,
    })


@require_POST
def newsletter_subscribe(request):
    if request.POST.get('consent') != 'yes':
        messages.error(request, 'Please consent to receive email updates before subscribing.')
        return redirect('home')

    email = request.POST.get('email', '').strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, 'Enter a valid email address to subscribe.')
        return redirect('home')

    subscriber, created = NewsletterSubscriber.objects.get_or_create(
        email=email,
        defaults={'is_active': True},
    )
    if not created and not subscriber.is_active:
        subscriber.is_active = True
        subscriber.save(update_fields=['is_active'])

    if created:
        messages.success(request, 'You are subscribed to OWNEATMART updates.')
    else:
        messages.info(request, 'This email is already subscribed.')
    return redirect('home')


def home_new_arrivals(request):
    category = request.GET.get('category', 'footwear')
    products = Product.objects.filter(
        is_active=True,
    ).filter(
        _category_q(category),
    ).order_by('-created_at')[:8].select_related('brand_ref').prefetch_related(
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
        Prefetch('variant_images', queryset=ProductImage.objects.all()),
    )

    data = []
    for p in products:
        all_imgs = p.all_images
        primary = all_imgs[0] if all_imgs else ''
        hover = all_imgs[1] if len(all_imgs) > 1 else ''
        variants = list(p.variants.all())
        prices = [v.price for v in variants]
        mrps = [v.mrp for v in variants]
        min_price = min(prices) if prices else p.price
        max_price = max(prices) if prices else p.price
        eff_mrp = max(mrps) if mrps else p.mrp
        disc = int(((float(eff_mrp) - float(min_price)) / float(eff_mrp)) * 100) if float(eff_mrp) > 0 else 0
        colors = []
        seen_color_ids = set()
        for variant in variants:
            if variant.color and variant.color_id not in seen_color_ids:
                seen_color_ids.add(variant.color_id)
                colors.append({
                    'name': variant.color.name,
                    'hex': variant.color.hex_code,
                })
        if not colors and p.color:
            colors.append({'name': p.color, 'hex': resolve_color_hex(p.color)})

        data.append({
            'id': p.id,
            'name': p.name,
            'slug': p.slug,
            'article': p.article,
            'url': reverse('product_detail', args=[p.id]),
            'brand': p.brand_ref.name if p.brand_ref else '',
            'price': float(min_price),
            'max_price': float(max_price) if max_price != min_price else None,
            'mrp': float(eff_mrp),
            'discount': disc,
            'image': primary,
            'hover_image': hover,
            'colors': colors,
        })

    return JsonResponse({'products': data})


def product_list(request):
    products = Product.objects.filter(is_active=True).select_related(
        'brand_ref',
        'sub_category__main_category',
    ).prefetch_related(
        Prefetch(
            'variants',
            queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
        ),
        Prefetch(
            'variant_images',
            queryset=ProductImage.objects.all(),
        ),
    )

    brand_filters = [v.strip() for v in request.GET.getlist('brand') if v.strip()]
    main_category_filters = [v.strip() for v in request.GET.getlist('main_category') if v.strip()]
    sub_category_filters = [v.strip() for v in request.GET.getlist('category') if v.strip()]
    gender_filters = [v.strip() for v in request.GET.getlist('gender') if v.strip()]
    size_filters = [v.strip() for v in request.GET.getlist('size') if v.strip()]
    color_filters = [v.strip() for v in request.GET.getlist('color') if v.strip()]
    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')
    search_query = request.GET.get('q')
    sort_by = request.GET.get('sort')

    # Keep the original single-value context available for older templates,
    # while accepting multiple values from the filter drawer.
    brand_filter = brand_filters[0] if brand_filters else ''
    main_category_filter = main_category_filters[0] if main_category_filters else ''
    sub_category_filter = sub_category_filters[0] if sub_category_filters else ''
    gender_filter = gender_filters[0] if gender_filters else ''
    size_filter = size_filters[0] if size_filters else ''
    color_filter = color_filters[0] if color_filters else ''

    # Product-level filters (no duplicates)
    if brand_filters:
        brand_q = Q()
        for value in brand_filters:
            brand_q |= Q(brand_ref__name__iexact=value)
        products = products.filter(brand_q)
    if main_category_filters:
        products = products.filter(sub_category__main_category_id__in=main_category_filters)
    if sub_category_filters:
        products = products.filter(sub_category_id__in=sub_category_filters)
    if gender_filters:
        products = products.filter(gender__in=gender_filters)
    if search_query:
        products = products.filter(
            Q(name__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(brand_ref__name__icontains=search_query) |
            Q(article__icontains=search_query) |
            Q(sku__icontains=search_query)
        )

    # Variant-level filters (can introduce duplicates -> distinct)
    variant_q = Q()
    has_variant_filter = False
    if size_filters:
        size_q = Q()
        for value in size_filters:
            size_q |= Q(variants__size__name__iexact=value)
        variant_q &= size_q
        has_variant_filter = True
    if color_filters:
        # Support both legacy Product.color and ProductVariant color FK
        color_q = Q()
        legacy_color_q = Q()
        for value in color_filters:
            color_q |= Q(variants__color__name__iexact=value)
            legacy_color_q |= Q(color__iexact=value)
        products = products.filter(color_q | legacy_color_q).distinct()
        has_variant_filter = True
    if min_price:
        try:
            min_price_dec = Decimal(str(min_price))
            variant_q &= Q(variants__price__gte=min_price_dec)
            has_variant_filter = True
        except Exception:
            pass
    if max_price:
        try:
            max_price_dec = Decimal(str(max_price))
            variant_q &= Q(variants__price__lte=max_price_dec)
            has_variant_filter = True
        except Exception:
            pass

    if has_variant_filter:
        products = products.filter(variant_q, variants__is_active=True).distinct()

    # Default ordering: newest first (so newly added products appear on page 1)
    if not sort_by:
        sort_by = 'newest'

    if sort_by in ('price_low', 'price_high'):
        products = products.annotate(
            sort_price=Min('variants__price', filter=Q(variants__is_active=True))
        )
        products = products.order_by(f"{'' if sort_by == 'price_low' else '-'}sort_price")
    elif sort_by == 'newest':
        products = products.order_by('-created_at')
    elif sort_by == 'name':
        products = products.order_by('name')
    elif sort_by == 'discount':
        products = products.order_by('-discount')
    elif sort_by == 'popularity':
        products = products.order_by('-featured', '-created_at')

    # Pagination
    paginator = Paginator(products, 12)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    # Pre-compute product data from prefetched relations (zero extra queries)
    product_items = []

    # Batch query StoreInventory for all variants on this page
    all_page_variants = []
    for p in page_obj:
        all_page_variants.extend(p.variants.all())
    variant_store_stock = get_variants_store_stock_batch(all_page_variants)

    for p in page_obj:
        all_images = list(p.variant_images.all())
        primary_image = p.primary_image

        hover_image = ''
        if len(all_images) > 1:
            second_img = all_images[1]
            hover_image = second_img.image.url if second_img.image else (second_img.image_url or '')

        colors = []
        seen_color_ids = set()
        for v in p.variants.all():
            if v.color and v.color_id not in seen_color_ids:
                seen_color_ids.add(v.color_id)
                colors.append({'name': v.color.name, 'hex': v.color.hex_code})
        if not colors and p.color:
            colors.append({'name': p.color, 'hex': resolve_color_hex(p.color)})

        variant_prices = [v.price for v in p.variants.all()]
        variant_mrps = [v.mrp for v in p.variants.all()]
        min_price_val = min(variant_prices) if variant_prices else p.price
        max_price_val = max(variant_prices) if variant_prices else p.price
        effective_mrp = max(variant_mrps) if variant_mrps else p.mrp
        discount_pct = int(((float(effective_mrp) - float(min_price_val)) / float(effective_mrp)) * 100) if float(effective_mrp) > 0 else 0
        total_stock = sum(variant_store_stock.get(v.id, v.stock) for v in p.variants.all())

        product_items.append({
            'id': p.id,
            'name': p.name,
            'article': p.article,
            'slug': p.slug,
            'brand': p.brand_ref.name if p.brand_ref else '',
            'min_price': min_price_val,
            'max_price': max_price_val,
            'effective_mrp': effective_mrp,
            'discount_percent': discount_pct,
            'total_stock': total_stock,
            'primary_image': primary_image,
            'hover_image': hover_image,
            'colors': colors,
        })

    # Filter sidebar data
    brands = Brand.objects.filter(is_active=True, products__is_active=True).annotate(
        product_count=Count('products', filter=Q(products__is_active=True))
    ).filter(product_count__gt=0).order_by('name')

    main_categories = MainCategory.objects.filter(
        is_active=True
    ).order_by('sort_order', 'name')

    subcategories_qs = SubCategory.objects.filter(
        is_active=True, products__is_active=True
    )
    if main_category_filters:
        subcategories_qs = subcategories_qs.filter(main_category_id__in=main_category_filters)
    subcategories = subcategories_qs.distinct().order_by('sort_order', 'name')

    sizes = Size.objects.filter(
        variants__product__is_active=True, variants__is_active=True
    ).distinct().order_by('sort_order')

    colors_qs = Color.objects.filter(
        variants__product__is_active=True, variants__is_active=True
    ).distinct().order_by('sort_order')
    modern_color_names = set(colors_qs.values_list('name', flat=True))

    # Also include colors from legacy Product.color field
    legacy_color_names = Product.objects.filter(is_active=True).exclude(color='').values_list('color', flat=True).distinct().order_by('color')
    legacy_color_set = set()
    legacy_colors = []
    for legacy_color_name in legacy_color_names:
        if legacy_color_name in modern_color_names:
            continue
        if legacy_color_name not in legacy_color_set:
            legacy_color_set.add(legacy_color_name)
            legacy_colors.append({
                'name': legacy_color_name,
                'hex': resolve_color_hex(legacy_color_name),
            })

    genders = GENDER_CHOICES

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if is_ajax:
        data = []
        for item in product_items:
            data.append({
                'id': item['id'],
                'name': item['name'],
                'slug': item['slug'],
                'brand': item['brand'],
                'price': float(item['min_price']),
                'max_price': float(item['max_price']) if item['max_price'] != item['min_price'] else None,
                'mrp': float(item['effective_mrp']),
                'discount': item['discount_percent'],
                'image': item['primary_image'] or '',
                'hover_image': item['hover_image'],
                'colors': item['colors'],
                'total_stock': item['total_stock'],
            })
        # Build categories JSON for dynamic filter update
        subcats_data = []
        for sc in subcategories:
            subcats_data.append({
                'id': sc.id,
                'name': sc.name,
                'main_category_id': sc.main_category_id,
            })
        main_cats_data = [{'id': mc.id, 'name': mc.name} for mc in main_categories]
        # Render cards with the exact same Django template used for the
        # initial (non-AJAX) page so page 1, page 2, ... stay identical.
        products_html = [
            render_to_string(
                'store/includes/product_grid_item.html',
                {'item': item},
                request=request,
            )
            for item in product_items
        ]
        return JsonResponse({
            'products': data,
            'products_html': products_html,
            'count': paginator.count,
            'num_pages': paginator.num_pages,
            'current_page': page_obj.number,
            'subcategories': subcats_data,
            'main_categories': main_cats_data,
        })

    base_url = request.build_absolute_uri('/').rstrip('/')
    breadcrumb_items = [
        {'name': 'Home', 'url': base_url + reverse('home')},
        {'name': 'Products', 'url': base_url + reverse('product_list')},
    ]
    if main_category_filter:
        try:
            mc = MainCategory.objects.get(id=main_category_filter)
            breadcrumb_items.append({'name': mc.name, 'url': ''})
        except MainCategory.DoesNotExist:
            pass

    return render(request, 'store/products.html', {
        'product_items': product_items,
        'page_obj': page_obj,
        'brands': brands,
        'main_categories': main_categories,
        'subcategories': subcategories,
        'sizes': sizes,
        'colors': colors_qs,
        'legacy_colors': legacy_colors,
        'genders': genders,
        'selected_brand': brand_filter,
        'selected_main_category': main_category_filter,
        'selected_category': sub_category_filter,
        'selected_gender': gender_filter,
        'selected_size': size_filter,
        'selected_color': color_filter,
        'selected_brands': brand_filters,
        'selected_main_categories': main_category_filters,
        'selected_categories': sub_category_filters,
        'selected_genders': gender_filters,
        'selected_sizes': size_filters,
        'selected_colors': color_filters,
        'selected_sort': sort_by,
        'seo_item_list_schema': build_item_list_schema(product_items, 'Products', request),
        'seo_breadcrumb_schema': build_breadcrumb_schema(breadcrumb_items),
        'seo_canonical': clean_canonical_url(request),
    })


def product_detail(request, product_id=None, slug=None):
    product_queryset = Product.objects.prefetch_related(
        Prefetch(
            'variants',
            queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
        ),
        Prefetch(
            'variant_images',
            queryset=ProductImage.objects.select_related('color', 'variant__color'),
        ),
    ).select_related('brand_ref', 'sub_category__main_category')
    if slug and not product_id:
        product = get_object_or_404(product_queryset, slug=slug, is_active=True)
        product_id = product.id
    else:
        product = get_object_or_404(product_queryset, id=product_id, is_active=True)

    if slug and product.slug and slug != product.slug:
        return redirect('product_detail', product_id=product.id, permanent=True)

    # Use ProductVariant colors when present; retain legacy same-SKU sibling products.
    variants = list(product.variants.all())
    variant_colors = []
    seen_color_ids = set()
    for variant in variants:
        if variant.color_id and variant.color_id not in seen_color_ids:
            seen_color_ids.add(variant.color_id)
            variant_colors.append(variant.color)

    color_options = []
    if variant_colors:
        color_options = [
            {
                'name': color.name,
                'color_id': color.id,
                'product_id': product.id,
                'url': reverse('product_detail', args=[product.id]),
                'images': get_product_images_for_color(
                    product, color_id=color.id, color_name=color.name,
                ),
            }
            for color in variant_colors
        ]
    else:
        family_sku = product.parent_sku or product.sku
        if family_sku:
            family_products = list(
                Product.objects.filter(is_active=True)
                .filter(
                    Q(sku=family_sku) |
                    Q(parent_sku=family_sku) |
                    Q(parent_sku=product.sku)
                )
                .filter(color__gt='')
                .exclude(color__isnull=True)
                .prefetch_related(
                    Prefetch(
                        'variants',
                        queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
                    ),
                    Prefetch(
                        'variant_images',
                        queryset=ProductImage.objects.select_related('color', 'variant__color'),
                    ),
                )
                .select_related('brand_ref')
                .order_by('id')
            )
            by_color = {}
            for sibling in family_products:
                key = sibling.color.strip().casefold()
                if key and key not in by_color:
                    by_color[key] = sibling
            if product.color.strip():
                by_color.setdefault(product.color.strip().casefold(), product)
            color_options = [
                {
                    'name': sibling.color,
                    'color_id': None,
                    'product_id': sibling.id,
                    'url': reverse('product_detail', args=[sibling.id]),
                    'images': get_product_images_for_color(
                        sibling, color_name=sibling.color,
                    ),
                }
                for sibling in by_color.values()
            ]

    selected_color_id = request.GET.get('color_id')
    selected_color = next(
        (option for option in color_options
         if selected_color_id and str(option['color_id']) == selected_color_id),
        None,
    )
    if selected_color is None:
        selected_color = next(
            (option for option in color_options
             if product.color and option['name'].casefold() == product.color.casefold()),
            None,
        )
    if selected_color is None:
        selected_color = next(
            (option for option in color_options if option['product_id'] == product.id),
            None,
        )
    selected_color_id = selected_color['color_id'] if selected_color else None
    selected_color_name = selected_color['name'] if selected_color else ''
    product_images = (
        selected_color['images'] if selected_color else
        get_product_images_for_color(product)
    )
    color_options_data = [
        {
            'name': option['name'],
            'color_id': option['color_id'],
            'product_id': option['product_id'],
            'url': option['url'],
            'images': option['images'],
        }
        for option in color_options
    ]
    initial_variants = [
        variant for variant in variants
        if selected_color_id is None or variant.color_id == selected_color_id
    ]
    initial_variant = next(
        (variant for variant in initial_variants if variant.stock > 0),
        initial_variants[0] if initial_variants else None,
    )
    if initial_variant:
        detail_price = initial_variant.price
        detail_mrp = initial_variant.mrp
        initial_sku = initial_variant.sku
        initial_barcode = initial_variant.barcode or product.barcode
    else:
        detail_mrp, detail_price = get_product_price_details(product)
        initial_sku = product.sku or ''
        initial_barcode = product.barcode or ''
    detail_discount = (
        round((detail_mrp - detail_price) * 100 / detail_mrp)
        if detail_mrp and detail_mrp > detail_price else 0
    )
    family_product_ids = {
        option['product_id'] for option in color_options
        if option['product_id'] != product.id
    }

    specific_category_q = Q()
    broad_category_q = Q()
    if product.sub_category_id:
        specific_category_q |= Q(sub_category_id=product.sub_category_id)
        if product.sub_category.main_category_id:
            broad_category_q |= Q(
                sub_category__main_category_id=product.sub_category.main_category_id,
            )
    if product.category_id:
        specific_category_q |= Q(category_id=product.category_id)
        specific_category_q |= Q(category__parent_id=product.category_id)
        if product.category.parent_id:
            broad_category_q |= Q(category_id=product.category.parent_id)
            broad_category_q |= Q(category__parent_id=product.category.parent_id)

    related_base = Product.objects.filter(is_active=True).exclude(id=product.id)
    if family_product_ids:
        related_base = related_base.exclude(id__in=family_product_ids)
    if product.sku:
        related_base = related_base.exclude(sku=product.sku)
    if product.parent_sku:
        related_base = related_base.exclude(parent_sku=product.parent_sku)

    def related_queryset(query):
        return related_base.filter(query).prefetch_related(
            Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
            Prefetch('variant_images', queryset=ProductImage.objects.filter(is_primary=True)),
        ).select_related('brand_ref').distinct().order_by(
            '-featured', '-created_at', 'id',
        )

    related_products = []

    def add_related(query):
        remaining = 8 - len(related_products)
        if remaining <= 0 or not query:
            return
        seen_ids = {item.id for item in related_products}
        candidates = related_queryset(query).exclude(id__in=seen_ids)[:remaining]
        related_products.extend(candidates)

    add_related(specific_category_q)
    if product.gender:
        add_related(Q(gender=product.gender))
    add_related(broad_category_q)

    reviews = Review.objects.filter(product=product).select_related('user')
    avg_rating = reviews.aggregate(avg=Avg('rating'))['avg'] or 0

    variants_for_color = [
        variant for variant in variants
        if selected_color_id is None or variant.color_id == selected_color_id
    ]
    sizes = list({
        variant.size_id: variant.size
        for variant in variants_for_color if variant.size_id
    }.values())
    sizes.sort(key=lambda size: (size.sort_order, size.name))

    # Compute size availability
    size_data = []
    for s in sizes:
        variants_for_size = [
            variant for variant in variants_for_color if variant.size_id == s.id
        ]
        v_store_stock = get_variants_store_stock_batch(list(variants_for_size))
        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in variants_for_size)
        size_data.append({
            'id': s.id,
            'name': s.name,
            'available': total_stock > 0,
        })

    # Wishlist check
    is_in_wishlist = False
    if request.user.is_authenticated:
        is_in_wishlist = Wishlist.objects.filter(user=request.user, product=product).exists()

    has_purchased = False
    if request.user.is_authenticated:
        has_purchased = OrderItem.objects.filter(
            order__user=request.user,
            order__status='delivered',
            product=product
        ).exists()

    main_category = product.sub_category.main_category if product.sub_category and product.sub_category.main_category_id else None
    sub_category = product.sub_category

    base_url = request.build_absolute_uri('/').rstrip('/')
    breadcrumb_items = [
        {'name': 'Home', 'url': base_url + reverse('home')},
        {'name': 'Products', 'url': base_url + reverse('product_list')},
    ]
    if main_category:
        breadcrumb_items.append({
            'name': main_category.name,
            'url': base_url + reverse('product_list') + f'?main_category={main_category.id}',
        })
    if sub_category:
        breadcrumb_items.append({'name': sub_category.name, 'url': ''})
    else:
        breadcrumb_items.append({'name': product.name, 'url': ''})

    size_chart_url = product.size_chart or ''
    if not size_chart_url and product.brand_ref:
        from .models import BrandSizeChart
        chart = BrandSizeChart.objects.filter(
            brand=product.brand_ref,
            gender=product.gender,
            is_active=True,
        ).first()
        if chart:
            size_chart_url = chart.image_url or (chart.image.url if chart.image else '')

    return render(request, 'store/product_detail.html', {
        'product': product,
        'color_options': color_options,
        'color_options_data': color_options_data,
        'has_sku_colors': bool(color_options and color_options[0]['color_id'] is None),
        'product_family_sku': product.parent_sku or product.sku or '',
        'selected_color_id': selected_color_id,
        'selected_color_name': selected_color_name,
        'initial_sku': initial_sku,
        'initial_barcode': initial_barcode,
        'detail_price': detail_price,
        'detail_mrp': detail_mrp,
        'detail_discount': detail_discount,
        'sizes': sizes,
        'size_data': size_data,
        'is_in_wishlist': is_in_wishlist,
        'related_products': related_products,
        'reviews': reviews,
        'avg_rating': avg_rating,
        'has_purchased': has_purchased,
        'product_images': product_images,
        'main_category': main_category,
        'sub_category': sub_category,
        'size_chart': size_chart_url,
        'seo_product_schema': build_product_schema(product, request),
        'seo_breadcrumb_schema': build_breadcrumb_schema(breadcrumb_items),
        'seo_canonical': clean_canonical_url(request),
    })


def get_variant(request):
    product_id = request.GET.get('product_id')
    color_id = request.GET.get('color_id')
    size_id = request.GET.get('size_id')
    color_name = request.GET.get('color')
    size_name = request.GET.get('size')

    if not product_id:
        return JsonResponse({'error': 'product_id required'}, status=400)

    try:
        product = Product.objects.prefetch_related(
            Prefetch(
                'variant_images',
                queryset=ProductImage.objects.select_related('color', 'variant__color'),
            ),
            Prefetch(
                'variants',
                queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
            ),
        ).get(id=product_id, is_active=True)
    except Product.DoesNotExist:
        return JsonResponse({'error': 'Product not found'}, status=404)

    qs = ProductVariant.objects.filter(is_active=True).select_related('color', 'size')

    if color_id:
        qs = qs.filter(color_id=color_id)
    elif color_name:
        qs = qs.filter(color__name__iexact=color_name)

    if size_id:
        qs = qs.filter(size_id=size_id)
    elif size_name:
        qs = qs.filter(size__name__iexact=size_name)

    variant = qs.filter(product=product).first()

    if not variant:
        return JsonResponse({'found': False, 'product_id': product.id})

    imgs = get_product_images_for_color(
        product,
        color_id=variant.color_id,
        color_name=variant.color.name if variant.color else '',
    )
    thumb = imgs[0] if imgs else ''

    effective_stock = get_variant_effective_stock(variant)

    # Available sizes for the selected color (for rendering size buttons)
    target_color_id = color_id if color_id is not None else variant.color_id
    sizes_qs = ProductVariant.objects.filter(
        product=product, color_id=target_color_id, is_active=True,
    ).select_related('size').order_by('size__sort_order', 'size__name')

    size_variants = list(sizes_qs)
    size_store_stock = get_variants_store_stock_batch(size_variants)
    available_sizes = [
        {
            'id': s.id,
            'name': s.size.name if s.size else '',
            'stock': size_store_stock.get(s.id, s.stock),
            'available': size_store_stock.get(s.id, s.stock) > 0,
        }
        for s in size_variants if s.size
    ]

    return JsonResponse({
        'id': variant.id,
        'product_id': product.id,
        'sku': variant.sku,
        'price': str(variant.price),
        'mrp': str(variant.mrp),
        'stock': effective_stock,
        'barcode': variant.barcode or '',
        'image': thumb or '',
        'images': imgs,
        'color': variant.color.name if variant.color else '',
        'color_id': variant.color_id,
        'color_hex': variant.color.hex_code if variant.color else '',
        'size': variant.size.name if variant.size else '',
        'size_id': variant.size_id,
        'discount': variant.discount_percent,
        'available_sizes': available_sizes,
        'found': True,
    })


def get_available_sizes(request):
    product_id = request.GET.get('product_id')
    color_id = request.GET.get('color_id')
    if not product_id:
        return JsonResponse({'error': 'product_id required'}, status=400)
    try:
        product = Product.objects.get(id=product_id, is_active=True)
    except Product.DoesNotExist:
        return JsonResponse({'error': 'Product not found'}, status=404)

    sizes = product.get_available_sizes(color_id)
    variants = []
    for s in sizes:
        qs = ProductVariant.objects.filter(product=product, size=s, is_active=True)
        if color_id:
            qs = qs.filter(color_id=color_id)
        v = qs.first()
        if v:
            variants.append(v)
    v_store_stock = get_variants_store_stock_batch(variants)
    size_details = []
    for s in sizes:
        qs = ProductVariant.objects.filter(product=product, size=s, is_active=True)
        if color_id:
            qs = qs.filter(color_id=color_id)
        v = qs.first()
        stock_count = v_store_stock.get(v.id, v.stock) if v else 0
        size_details.append({
            'id': s.id,
            'name': s.name,
            'stock': stock_count,
            'available': stock_count > 0,
        })

    return JsonResponse({'sizes': size_details})


def get_available_colors(request):
    product_id = request.GET.get('product_id')
    size_id = request.GET.get('size_id')
    if not product_id:
        return JsonResponse({'error': 'product_id required'}, status=400)
    try:
        product = Product.objects.get(id=product_id, is_active=True)
    except Product.DoesNotExist:
        return JsonResponse({'error': 'Product not found'}, status=404)

    qs = product.variants.filter(is_active=True)
    if size_id:
        qs = qs.filter(size_id=size_id)
    colors = Color.objects.filter(variants__in=qs).distinct().order_by('sort_order')
    # Get available count per color
    color_details = []
    for c in colors:
        variant_count = product.variants.filter(is_active=True, color=c).count()
        color_variants = list(product.variants.filter(is_active=True, color=c))
        v_store_stock = get_variants_store_stock_batch(color_variants)
        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in color_variants)
        color_details.append({
            'id': c.id,
            'name': c.name,
            'hex': c.hex_code,
            'variant_count': variant_count,
            'total_stock': total_stock,
            'available': total_stock > 0,
        })

    return JsonResponse({'colors': color_details})


def product_variants_by_sku(request, sku, color_name):
    """API endpoint: /api/product-variants/<sku>/<color>/
    Returns all size variants for a given SKU + color combo.
    Each size includes the specific product_id for that size+color combination."""
    products = Product.objects.filter(
        Q(sku=sku) | Q(parent_sku=sku),
        is_active=True,
    ).select_related('brand_ref').prefetch_related(
        Prefetch(
            'variants',
            queryset=ProductVariant.objects.filter(is_active=True).select_related(
                'color', 'size', 'product__brand_ref',
            ),
        ),
        Prefetch(
            'variant_images',
            queryset=ProductImage.objects.select_related('color', 'variant__color'),
        ),
    )
    products = list(products)
    if not products:
        return JsonResponse({'error': 'No products found for this SKU'}, status=404)

    first = products[0]
    color_products = [
        product for product in products
        if product.color and product.color.casefold() == color_name.casefold()
    ]
    if not color_products:
        color_products = products

    sizes = []
    images = []
    seen_images = set()
    price_set = set()
    sale_price_set = set()

    # Check if products use the variant system (ProductVariant with FK to Size)
    variants_by_product = {
        product.id: list(product.variants.all())
        for product in color_products
    }
    uses_variants = any(variants_by_product.values())

    if uses_variants:
        # Use ProductVariant system - get sizes from variant records
        seen = set()
        all_vars = []
        for p in color_products:
            product_variants = variants_by_product[p.id]
            color_id = None
            for v in product_variants:
                if v.color and v.color.name.lower() == color_name.lower():
                    color_id = v.color_id
                    break
            if color_id is None and p.color and p.color.lower() == color_name.lower():
                for v in product_variants:
                    if v.color_id:
                        color_id = v.color_id
                        break
            if color_id is None and product_variants:
                color_id = product_variants[0].color_id

            all_vars.extend(
                variant for variant in product_variants
                if color_id is None or variant.color_id == color_id
            )
        all_vars.sort(key=lambda variant: (
            variant.size.sort_order if variant.size else 9999,
            variant.size.name if variant.size else '',
        ))
        v_store_stock = get_variants_store_stock_batch(all_vars)
        for v in all_vars:
            key = (v.size_id, v.size.name if v.size else '')
            if key not in seen:
                seen.add(key)
                stock_count = v_store_stock.get(v.id, v.stock)
                sizes.append({
                    'product_id': v.product_id,
                    'variant_id': v.id,
                    'size_id': v.size_id,
                    'size': v.size.name if v.size else 'One Size',
                    'stock': stock_count,
                    'available': stock_count > 0,
                    'sort_order': v.size.sort_order if v.size else 9999,
                    'sku': v.sku,
                    'barcode': v.barcode,
                    'price': str(v.price),
                    'mrp': str(v.mrp),
                    'name': v.product.name,
                    'brand': v.product.brand_ref.name if v.product.brand_ref else v.product.brand,
                    'gender': v.product.gender,
                    'description': v.product.description,
                    'product_details': v.product.product_details,
                })
        for p in color_products:
            price_set.update(v.mrp for v in variants_by_product[p.id])
            sale_price_set.update(v.price for v in variants_by_product[p.id])
            for img in get_product_images_for_color(p, color_name=color_name):
                if img not in seen_images:
                    seen_images.add(img)
                    images.append(img)
    else:
        # Use legacy Product.size and Product.stock fields
        size_names = {p.size for p in color_products if p.size}
        size_order_map = {}
        if size_names:
            for s in Size.objects.filter(name__in=size_names).only('name', 'sort_order'):
                size_order_map[s.name] = s.sort_order

        for p in color_products:
            mrp, sale_price = get_product_price_details(p)
            price_set.add(mrp)
            sale_price_set.add(sale_price)
            if p.size:
                sizes.append({
                    'product_id': p.id,
                    'variant_id': None,
                    'size_id': None,
                    'size': p.size,
                    'stock': p.stock,
                    'available': p.stock > 0,
                    'sort_order': size_order_map.get(p.size, 9999),
                    'sku': p.sku or '',
                    'barcode': p.barcode or '',
                    'price': str(sale_price),
                    'mrp': str(mrp),
                    'name': p.name,
                    'brand': p.brand_ref.name if p.brand_ref else p.brand,
                    'gender': p.gender,
                    'description': p.description,
                    'product_details': p.product_details,
                })
            for img in get_product_images_for_color(p, color_name=color_name):
                if img not in seen_images:
                    seen_images.add(img)
                    images.append(img)

    sizes.sort(key=lambda x: (x['sort_order'], x['size']))
    prices = sorted(price_set)
    sale_prices = sorted(sale_price_set)

    return JsonResponse({
        'product_id': first.id,
        'sku': sku,
        'color': color_name,
        'sizes': sizes,
        'images': images,
        'price': str(prices[-1]) if prices else '0',
        'sale_price': str(sale_prices[0]) if sale_prices else '0',
        'total_stock': sum(s['stock'] for s in sizes),
    })


def product_colors_by_sku(request, sku):
    """Return all distinct colors for products sharing the same SKU."""
    products = Product.objects.filter(sku=sku, is_active=True)
    colors = products.values('color').distinct().exclude(color='')
    result = []
    for c in colors:
        name = c['color']
        count = products.filter(color__iexact=name).count()
        total_stock = sum(p.stock for p in products.filter(color__iexact=name))
        result.append({
            'color': name,
            'count': count,
            'total_stock': total_stock,
            'available': total_stock > 0,
        })
    return JsonResponse({'colors': result})


def user_login(request):
    from .store_access import is_store_scoped_user, store_login_redirect

    if request.user.is_authenticated:
        return redirect(store_login_redirect(request.user))
    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']
            user = authenticate(username=email, password=password)
            if user is not None:
                if not user.is_staff or is_store_scoped_user(user):
                    login(request, user)
                    messages.success(request, f'Welcome back, {user.first_name}!')
                    if is_store_scoped_user(user):
                        return redirect('rbac_select_store')
                    next_url = request.POST.get('next') or request.GET.get('next')
                    if next_url and url_has_allowed_host_and_scheme(
                        next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure(),
                    ):
                        return redirect(next_url)
                    return redirect('home')
                else:
                    messages.error(request, 'Please use admin login for admin accounts.')
            else:
                messages.error(request, 'Invalid email or password.')
    else:
        form = LoginForm()
    return render(request, 'store/login.html', {'form': form})


def _find_user_by_phone(raw_phone):
    """Return the user whose profile phone matches ``raw_phone``."""
    normalized = normalize_phone_number(raw_phone)
    if not normalized:
        return None

    digits = normalized.lstrip('+')
    last_ten = digits[-10:]
    # Cover the formats usually stored by older signups before matching in Python.
    candidates = (
        UserProfile.objects.exclude(phone='')
        .filter(Q(phone__in={
            digits,
            last_ten,
            f'0{last_ten}',
            f'+{digits}',
        }) | Q(phone__endswith=last_ten))
        .select_related('user')
    )
    for profile in candidates:
        if normalize_phone_number(profile.phone) == normalized:
            return profile.user

    # Fall back to a full scan for unusual formatting such as spaces or dashes.
    for profile in UserProfile.objects.exclude(phone='').select_related('user'):
        if normalize_phone_number(profile.phone) == normalized:
            return profile.user
    return None


def login_otp(request):
    from .store_access import store_login_redirect

    if request.user.is_authenticated:
        return redirect(store_login_redirect(request.user))
    if request.method == 'POST':
        identifier = (
            request.POST.get('identifier')
            or request.POST.get('email')
            or ''
        ).strip()
        if not identifier:
            messages.error(request, 'Please enter your email address or mobile number.')
            return render(request, 'store/login_otp.html')
        User = get_user_model()
        if '@' in identifier:
            user = User.objects.filter(email__iexact=identifier).order_by('id').first()
        else:
            user = _find_user_by_phone(identifier)
        if user is None:
            messages.error(request, 'No account found with this email or mobile number.')
            return render(request, 'store/login_otp.html')
        if not user.is_active:
            messages.error(request, 'This account is inactive.')
            return render(request, 'store/login_otp.html')

        profile = getattr(user, 'profile', None)
        phone = profile.phone if profile is not None else ''
        account_email = user.email

        otp = str(random.randint(100000, 999999))
        # Only the newest unused code should be accepted.
        LoginOTP.objects.filter(email=account_email, is_used=False).update(is_used=True)
        LoginOTP.objects.create(email=account_email, otp=otp)

        email_sent = False
        try:
            subject = 'Your Login OTP'
            html_content = render_to_string('store/email/login_otp_email.html', {
                'otp': otp,
                'user': user,
            })
            text_content = strip_tags(html_content)
            email_msg = EmailMultiAlternatives(
                subject=subject,
                body=text_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[account_email],
            )
            email_msg.attach_alternative(html_content, 'text/html')
            email_msg.send()
            email_sent = True
        except Exception:
            logger.exception('Failed to send login OTP email to %s', account_email)

        # Send the same code over Twilio SMS when the account has a mobile number.
        sms_result = send_otp_sms(phone, otp) if phone else {'sent': False, 'reason': 'no-phone'}
        sms_sent = bool(sms_result.get('sent'))

        if not email_sent and not sms_sent:
            LoginOTP.objects.filter(email=account_email, is_used=False).update(is_used=True)
            messages.error(
                request,
                'We could not send your OTP right now. Please try again in a moment.',
            )
            return render(request, 'store/login_otp.html')

        request.session['otp_email'] = account_email
        masked_phone = sms_result.get('to') or mask_phone_number(phone)
        if sms_sent:
            request.session['otp_phone'] = masked_phone
        else:
            request.session.pop('otp_phone', None)

        if sms_sent and email_sent:
            messages.success(
                request,
                f'OTP sent to your email and mobile number {masked_phone}. '
                'It expires in 10 minutes.',
            )
        elif sms_sent:
            messages.success(
                request,
                f'OTP sent to your mobile number {masked_phone}. It expires in 10 minutes.',
            )
        else:
            messages.success(request, 'OTP sent to your email. It expires in 10 minutes.')
        return redirect('verify_otp_login')
    return render(request, 'store/login_otp.html')


def verify_otp_login(request):
    from .store_access import store_login_redirect

    if request.user.is_authenticated:
        return redirect(store_login_redirect(request.user))
    email = request.session.get('otp_email')
    if not email:
        messages.error(request, 'Session expired. Please request a new OTP.')
        return redirect('login_otp')
    otp_phone = request.session.get('otp_phone', '')
    if request.method == 'POST':
        otp_entered = request.POST.get('otp', '').strip()
        otp_obj = LoginOTP.objects.filter(email=email, is_used=False).last()
        if otp_obj and otp_obj.otp == otp_entered and not otp_obj.is_expired():
            otp_obj.is_used = True
            otp_obj.save()
            request.session.pop('otp_email', None)
            request.session.pop('otp_phone', None)
            User = get_user_model()
            user = User.objects.get(email=email)
            if not user.is_active:
                messages.error(request, 'This account is inactive.')
                return redirect('login_otp')
            login(request, user)
            messages.success(request, f'Welcome back, {user.first_name or user.email}!')
            return redirect(store_login_redirect(user))
        else:
            messages.error(request, 'Invalid or expired OTP.')
    return render(request, 'store/verify_otp.html', {'email': email, 'otp_phone': otp_phone})


def admin_login(request):
    from .store_access import is_store_scoped_user

    if request.user.is_authenticated and request.user.is_staff:
        if is_store_scoped_user(request.user):
            return redirect('rbac_select_store')
        try:
            if request.user.store:
                return redirect('store_dashboard_home')
        except Store.DoesNotExist:
            pass
        return redirect('admin_dashboard')
    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']
            user = authenticate(username=email, password=password)
            if user is not None and user.is_staff:
                login(request, user)
                if is_store_scoped_user(user):
                    return redirect('rbac_select_store')
                try:
                    store = user.store
                    messages.success(request, f'Welcome, {store.manager_name}!')
                    return redirect('store_dashboard_home')
                except Store.DoesNotExist:
                    messages.success(request, 'Admin login successful!')
                    return redirect('admin_dashboard')
            else:
                messages.error(request, 'Invalid admin credentials or insufficient permissions.')
    else:
        form = LoginForm()
    return render(request, 'store/admin_login.html', {'form': form})


@login_required
def store_dashboard(request):
    return redirect('store_dashboard_home')


def signup(request):
    if request.user.is_authenticated:
        return redirect('home')
    if request.method == 'POST':
        form = SignupForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.username = form.cleaned_data['email']
            user.save()
            # The post_save signal already creates the profile.
            UserProfile.objects.update_or_create(
                user=user,
                defaults={'phone': form.cleaned_data.get('phone', '')},
            )
            authenticated_user = authenticate(
                username=form.cleaned_data['email'],
                password=form.cleaned_data['password1']
            )
            if authenticated_user is not None:
                login(request, authenticated_user)
                messages.success(request, f'Account created successfully! Welcome, {user.first_name}!')
                return redirect('home')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = SignupForm()
    return render(request, 'store/signup.html', {'form': form})


def logout_view(request):
    logout(request)
    messages.success(request, 'You have been logged out successfully.')
    return redirect('home')


@login_required
@user_passes_test(is_admin)
def admin_dashboard(request):
    total_orders = Order.objects.count()
    total_products = Product.objects.filter(is_active=True).count()
    total_users = User.objects.filter(is_staff=False).count()
    total_revenue = Order.objects.filter(payment_status='completed').aggregate(
        total=models.Sum('total_amount')
    )['total'] or 0

    recent_orders = Order.objects.select_related('user').order_by('-created_at')[:10]
    low_stock_variants = ProductVariant.objects.filter(stock__lte=5, is_active=True).select_related('product', 'color', 'size')[:10]
    low_stock_products = Product.objects.filter(stock__lte=5, is_active=True)[:5]

    # Stats
    total_variants = ProductVariant.objects.filter(is_active=True).count()
    out_of_stock_variants = ProductVariant.objects.filter(stock=0, is_active=True).count()

    import_result = None
    if request.method == 'POST' and request.FILES.get('import_file'):
        file = request.FILES['import_file']
        ext = os.path.splitext(file.name)[1].lower()
        if ext not in ('.csv', '.xlsx'):
            messages.error(request, 'Only .csv and .xlsx files are supported.')
        else:
            from .import_utils import import_products_from_file
            result = import_products_from_file(file, ext)
            import_result = result
            if result['created'] or result['updated']:
                messages.success(request, f"Imported: {result['created']} created, {result['updated']} updated.")
            if result['errors']:
                for err in result['errors'][:10]:
                    messages.warning(request, err)
                if len(result['errors']) > 10:
                    messages.warning(request, f"... and {len(result['errors']) - 10} more errors.")
            return redirect('admin_dashboard')

    return render(request, 'store/admin_dashboard.html', {
        'total_orders': total_orders,
        'total_products': total_products,
        'total_users': total_users,
        'total_revenue': total_revenue,
        'recent_orders': recent_orders,
        'low_stock_products': low_stock_products,
        'low_stock_variants': low_stock_variants,
        'total_variants': total_variants,
        'out_of_stock_variants': out_of_stock_variants,
    })


@login_required
def add_to_cart(request, product_id):
    product = get_object_or_404(Product, id=product_id, is_active=True)

    if request.method == 'POST':
        try:
            data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
        except (json.JSONDecodeError, AttributeError):
            data = request.POST

        variant_id = data.get('variant_id')
        quantity = int(data.get('quantity', 1))
        selected_size = data.get('size', '')
        selected_color = data.get('color', '')
    else:
        variant_id = request.GET.get('variant_id')
        quantity = 1
        selected_size = request.GET.get('size', product.size)
        selected_color = request.GET.get('color', product.color)

    from .allocation import get_total_store_inventory

    variant = None
    stock_count = product.stock

    if variant_id:
        try:
            variant = ProductVariant.objects.get(id=variant_id, is_active=True)
        except ProductVariant.DoesNotExist:
            if request.method == 'POST':
                return JsonResponse({'error': 'Variant not found'}, status=404)
            messages.error(request, 'Variant not found.')
            return redirect('product_detail', product_id=product_id)
        store_stock = get_total_store_inventory(variant)
        stock_count = store_stock if store_stock > 0 else variant.stock
        selected_size = variant.size.name if variant.size else selected_size
        selected_color = variant.color.name if variant.color else selected_color
    elif selected_size or selected_color:
        variant_qs = ProductVariant.objects.filter(product=product, is_active=True)
        if selected_size:
            variant_qs = variant_qs.filter(size__name__iexact=selected_size)
        if selected_color:
            variant_qs = variant_qs.filter(color__name__iexact=selected_color)
        variant = variant_qs.first()
        if variant:
            variant_id = variant.id
            store_stock = get_total_store_inventory(variant)
            stock_count = store_stock if store_stock > 0 else variant.stock

    if stock_count <= 0:
        if request.method == 'POST':
            return JsonResponse({'error': 'Out of stock'}, status=400)
        messages.error(request, 'Sorry, this product is out of stock.')
        return redirect('product_detail', product_id=product_id)

    if quantity > stock_count:
        if request.method == 'POST':
            return JsonResponse({'error': f'Only {stock_count} in stock'}, status=400)
        messages.error(request, f'Only {stock_count} available.')
        return redirect('product_detail', product_id=product_id)

    cat_type = product.category_type
    if not cat_type and product.category:
        cat_name = (product.category.name + ' ' + (product.category.parent.name or '') if product.category.parent else product.category.name).lower()
        if any(kw in cat_name for kw in ['footwear', 'shoe', 'sneaker', 'boot', 'sandal']):
            cat_type = Product.FOOTWEAR
        elif any(kw in cat_name for kw in ['apparel', 'clothing', 'shirt', 't-shirt', 'dress', 'jacket', 'jeans']):
            cat_type = Product.APPAREL

    if not variant and not selected_size and not selected_color:
        if request.method == 'POST':
            return JsonResponse({'error': 'Please select a size'}, status=400)
        messages.error(request, 'Please select a size before adding to cart.')
        return redirect('product_detail', product_id=product_id)

    cart_item, created = Cart.objects.get_or_create(
        user=request.user,
        product=product,
        variant=variant,
        defaults={
            'quantity': quantity,
            'size': selected_size,
            'color': selected_color,
            'status': 'active',
        }
    )

    if not created:
        cart_item.status = 'active'
        if cart_item.quantity + quantity <= stock_count:
            cart_item.quantity += quantity
            cart_item.save()
            message = f'Added another {product.name} to cart!'
        else:
            if request.method == 'POST':
                return JsonResponse({'error': f'Only {stock_count} left in stock'}, status=400)
            messages.error(request, f'Cannot add more {product.name}. Only {stock_count} left in stock.')
            return redirect('cart')
    else:
        message = f'{product.name} added to cart!'

    cart_count = Cart.objects.filter(user=request.user).count()

    if request.method == 'POST':
        return JsonResponse({
            'status': 'ok',
            'message': message,
            'cart_count': cart_count,
            'item_id': cart_item.id,
        })

    messages.success(request, message)
    return redirect('cart')


@login_required
def cart(request):
    cart_items = Cart.objects.filter(user=request.user, status__in=['active', 'abandoned']).select_related('product', 'variant', 'product__brand_ref')

    from .allocation import get_total_store_inventory

    total = Decimal('0.00')
    total_mrp = Decimal('0.00')
    has_out_of_stock = False
    item_stock_map = {}
    item_details = {}
    for item in cart_items:
        mrp, price = get_product_price_details(item.product, item.variant)
        discount_pct = int(((mrp - price) / mrp) * 100) if mrp > 0 and mrp > price else 0
        savings = (mrp - price) * item.quantity if mrp > price else 0

        total += price * item.quantity
        total_mrp += mrp * item.quantity

        item_details[item.id] = {
            'price': price,
            'mrp': mrp,
            'discount_pct': discount_pct,
            'savings': savings,
            'line_total': price * item.quantity,
            'line_mrp': mrp * item.quantity,
        }

        if item.variant:
            store_stock = get_total_store_inventory(item.variant)
            effective_stock = store_stock if store_stock > 0 else item.variant.stock
        else:
            effective_stock = item.product.stock
        item_stock_map[item.id] = effective_stock
        if effective_stock <= 0 or item.quantity > effective_stock:
            has_out_of_stock = True

    total_discount = total_mrp - total

    return render(request, 'store/cart.html', {
        'cart_items': cart_items,
        'total': total,
        'total_mrp': total_mrp,
        'total_discount': total_discount,
        'item_stock_map': item_stock_map,
        'item_details': item_details,
        'has_out_of_stock': has_out_of_stock,
    })


@login_required
def update_cart(request, item_id):
    cart_item = get_object_or_404(Cart, id=item_id, user=request.user)
    if request.method == 'POST':
        action = request.POST.get('action')
        if cart_item.status == 'abandoned':
            Cart.objects.filter(user=cart_item.user, status='abandoned').update(status='active')
            cart_item.refresh_from_db()
        from .allocation import get_total_store_inventory
        if cart_item.variant:
            store_stock = get_total_store_inventory(cart_item.variant)
            stock_count = store_stock if store_stock > 0 else cart_item.variant.stock
        else:
            stock_count = cart_item.product.stock
        if action == 'increase':
            if cart_item.quantity < stock_count:
                cart_item.quantity += 1
                cart_item.save()
                messages.success(request, 'Cart updated!')
            else:
                messages.error(request, 'Cannot add more. Product stock limit reached.')
        elif action == 'decrease':
            if cart_item.quantity > 1:
                cart_item.quantity -= 1
                cart_item.save()
                messages.success(request, 'Cart updated!')
            else:
                cart_item.delete()
                messages.success(request, 'Item removed from cart!')
        elif action == 'remove':
            cart_item.delete()
            messages.success(request, 'Item removed from cart!')
    return redirect('cart')


@login_required
def clear_cart(request):
    Cart.objects.filter(user=request.user, status='active').delete()
    messages.success(request, 'Cart cleared successfully!')
    return redirect('cart')


def _assign_order_to_store(order):
    """Auto-assign order to the store with the most available inventory for ordered variants."""
    from .models import Store, StoreInventory
    items = order.items.select_related('variant')
    stores = Store.objects.filter(is_active=True)
    best_store = None
    best_count = -1
    for store in stores:
        total_available = 0
        has_all = True
        for item in items:
            if item.variant:
                si = StoreInventory.objects.filter(
                    store=store,
                    variant=item.variant,
                ).first()
                qty = si.quantity if si else 0
                if qty < item.quantity:
                    has_all = False
                    break
                total_available += qty
        if has_all and total_available > best_count:
            best_count = total_available
            best_store = store
    if best_store is None:
        for store in stores:
            total_available = 0
            for item in items:
                if item.variant:
                    si = StoreInventory.objects.filter(
                        store=store,
                        variant=item.variant,
                    ).first()
                    total_available += si.quantity if si else 0
            if total_available > best_count:
                best_count = total_available
                best_store = store
    return best_store


class PaymentGatewayError(Exception):
    """Raised when the payment gateway cannot start or confirm a payment."""


CASHFREE_PAID_STATUSES = cashfree_service.PAID_STATUSES
CASHFREE_FAILED_STATUSES = cashfree_service.FAILED_STATUSES


def _cashfree_customer_name(order):
    name = (order.customer_name or '').strip()
    if name:
        return name
    full_name = ''
    if order.user_id:
        full_name = f"{order.user.first_name} {order.user.last_name}".strip()
    return full_name or order.user.email or 'Customer'


def _cashfree_customer_phone(order):
    digits = re.sub(r'\D', '', order.customer_mobile or '')
    if len(digits) > 10:
        digits = digits[-10:]
    return digits if len(digits) == 10 else '9999999999'


def _create_cashfree_payment_link(order, request):
    """Create a Cashfree PG v2 order and return our checkout hand-off URL.

    The amount charged is always ``order.total_amount`` — the discounted
    selling price that the customer saw at checkout. No GST is added here.
    Cashfree's hosted checkout is opened by ``payment_checkout`` using the
    returned ``payment_session_id``.
    """
    if not order.cashfree_order_id:
        order.cashfree_order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
        order.save(update_fields=['cashfree_order_id'])

    # Cashfree only accepts HTTPS callback URLs. On plain-HTTP development
    # origins we omit them and let the checkout page verify the payment after
    # Cashfree's modal closes.
    return_url = cashfree_service.build_callback_url(
        request, f"/payment/success/?order_id={order.cashfree_order_id}"
    )

    try:
        gateway_response = cashfree_service.create_order(
            order_id=order.cashfree_order_id,
            amount=order.total_amount,
            customer_id=order.user_id,
            customer_name=_cashfree_customer_name(order),
            customer_email=order.user.email or f"customer{order.user_id}@example.com",
            customer_phone=_cashfree_customer_phone(order),
            note=f"Payment for order {order.order_number}",
            return_url=return_url,
            notify_url=return_url,
        )
    except cashfree_service.CashfreeError as exc:
        raise PaymentGatewayError(str(exc)) from exc

    session_id = gateway_response.get('payment_session_id') or ''
    if not session_id:
        raise PaymentGatewayError(
            'The payment gateway did not return a payment session.'
        )

    order.cashfree_payment_session_id = session_id
    order.save(update_fields=['cashfree_payment_session_id'])
    return reverse('payment_checkout', args=[order.order_number])


@login_required
def payment_checkout(request, order_number):
    """Open Cashfree's hosted checkout for a pending order payment."""
    order = get_object_or_404(Order, order_number=order_number, user=request.user)
    if order.payment_status == 'completed':
        return redirect('order_success', order_number=order.order_number)
    if not order.cashfree_payment_session_id:
        messages.error(
            request,
            'Your payment session has expired. Please start the payment again.',
        )
        return redirect('order_success', order_number=order.order_number)

    callback_path = f"/payment/success/?order_id={order.cashfree_order_id}"
    return render(request, 'store/payment_checkout.html', {
        'order': order,
        'payment_session_id': order.cashfree_payment_session_id,
        'cashfree_mode': cashfree_service.checkout_mode(),
        'cancel_url': reverse('order_success', args=[order.order_number]),
        'success_url': f"{reverse('payment_success')}?order_id={order.cashfree_order_id}",
        'has_return_url': bool(
            cashfree_service.build_callback_url(request, callback_path)
        ),
    })


def _order_ids_from_payload(value):
    """Yield every order id found in a (possibly nested) webhook payload."""
    if isinstance(value, dict):
        for key in ('order_id', 'orderId'):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                yield candidate.strip()
        for key in ('data', 'order', 'order_details'):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                yield from _order_ids_from_payload(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _order_ids_from_payload(item)


def _cashfree_order_id_from_request(request):
    candidates = [request.GET.get('order_id'), request.GET.get('orderId')]
    if request.method == 'POST':
        candidates.extend([
            request.POST.get('order_id'),
            request.POST.get('orderId'),
        ])
        if not request.POST:
            try:
                body = json.loads(request.body.decode('utf-8') or '{}')
            except (ValueError, UnicodeDecodeError):
                body = {}
            if isinstance(body, (dict, list)):
                candidates.extend(_order_ids_from_payload(body))
    for candidate in candidates:
        candidate = (candidate or '').strip()
        if candidate:
            return candidate
    return ''


def _fetch_cashfree_order_status(cashfree_order_id):
    try:
        status_response = cashfree_service.fetch_order(cashfree_order_id)
    except cashfree_service.CashfreeError as exc:
        raise PaymentGatewayError(str(exc)) from exc
    return cashfree_service.normalize_order(status_response)


def _confirm_order_payment(order, status_response):
    """Mark an order paid exactly once. Returns (order, newly_confirmed)."""
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.payment_status == 'completed':
            return locked, False
        locked.cashfree_reference_id = (
            status_response.get('referenceId') or locked.cashfree_reference_id
        )
        locked.cashfree_payment_status = 'completed'
        locked.payment_status = 'completed'
        if locked.status not in ('cancelled', 'returned'):
            locked.status = 'confirmed'
        locked.save(update_fields=[
            'cashfree_reference_id', 'cashfree_payment_status',
            'payment_status', 'status',
        ])
        return locked, True


@login_required
def checkout(request):
    cart_items = Cart.objects.filter(user=request.user, status__in=['active', 'abandoned']).select_related('product', 'variant', 'product__category')
    if not cart_items:
        messages.error(request, 'Your cart is empty!')
        return redirect('cart')

    for item in cart_items:
        from .allocation import get_total_store_inventory
        if item.variant:
            store_stock = get_total_store_inventory(item.variant)
            stock_count = store_stock if store_stock > 0 else item.variant.stock
        else:
            stock_count = item.product.stock
        if item.quantity > stock_count:
            messages.error(request, f'Sorry, only {stock_count} units of {item.product.name} are available.')
            return redirect('cart')

    total = Decimal('0.00')
    total_mrp = Decimal('0.00')
    item_details = {}
    for item in cart_items:
        mrp, price = get_product_price_details(item.product, item.variant)
        total += price * item.quantity
        total_mrp += mrp * item.quantity
        item_details[item.id] = {
            'price': price,
            'mrp': mrp,
            'discount': max(mrp - price, Decimal('0.00')),
            'discount_percent': (
                ((mrp - price) * Decimal('100') / mrp).quantize(Decimal('0.01'))
                if mrp else Decimal('0.00')
            ),
        }
    total_discount = total_mrp - total

    saved_addresses = Address.objects.filter(user=request.user)

    if request.method == 'POST':
        address_id = request.POST.get('saved_address')
        if address_id:
            addr = get_object_or_404(Address, id=address_id, user=request.user)
            data = request.POST.copy()
            data.update({
                'shipping_address': f"{addr.full_name}, {addr.address_line1}, {addr.address_line2}".rstrip(', '),
                'shipping_city': addr.city,
                'shipping_state': addr.state,
                'shipping_zipcode': addr.pincode,
                'shipping_country': addr.country,
            })
            form = CheckoutForm(data)
        else:
            form = CheckoutForm(request.POST)

        if form.is_valid():
            order = form.save(commit=False)
            order.user = request.user
            order.total_amount = total

            customer_name = f"{request.user.first_name} {request.user.last_name}".strip() or request.user.email
            order.customer_name = customer_name
            profile, _ = UserProfile.objects.get_or_create(user=request.user)
            order.customer_mobile = profile.phone or ''

            # Capture lat/lng from request if available (set via JS geolocation)
            lat = request.POST.get('latitude', '')
            lng = request.POST.get('longitude', '')
            if lat and lng:
                try:
                    order.customer_latitude = float(lat)
                    order.customer_longitude = float(lng)
                except (ValueError, TypeError):
                    pass

            order.billing_address = order.billing_address.strip() or (
                f'{order.shipping_address}, {order.shipping_city}, '
                f'{order.shipping_state} {order.shipping_zipcode}'
            )
            order.customer_gstin = (order.customer_gstin or '').strip().upper()
            from .allocation import find_best_store_for_order

            with transaction.atomic():
                order.save()
                for item in cart_items:
                    item_pricing = item_details[item.id]
                    OrderItem.objects.create(
                        order=order,
                        product=item.product,
                        variant=item.variant,
                        quantity=item.quantity,
                        price=item_pricing['price'],
                        mrp=item_pricing['mrp'],
                        sku=item.variant.sku if item.variant else '',
                        size=item.size,
                        color=item.color,
                    )
                allocated_store, can_fulfill = find_best_store_for_order(order)
                if allocated_store and can_fulfill:
                    order.assigned_store = allocated_store

                # GST details are only needed for the tax invoice. A missing
                # registration or HSN rate must never block a customer's
                # payment: the charged amount is always the discounted,
                # tax-inclusive total shown at checkout.
                try:
                    from .services.gst import (
                        GSTConfigurationError,
                        resolve_seller_registration,
                        snapshot_order_tax,
                        state_code_for_name,
                    )

                    registration = resolve_seller_registration(allocated_store)
                    if registration is not None:
                        order.seller_registration = registration
                    order.place_of_supply_state = (
                        order.billing_state.strip() or order.shipping_state
                    )
                    try:
                        order.place_of_supply_state_code = state_code_for_name(
                            order.place_of_supply_state
                        )
                    except GSTConfigurationError:
                        order.place_of_supply_state_code = ''
                    order.save(update_fields=[
                        'assigned_store', 'seller_registration',
                        'place_of_supply_state', 'place_of_supply_state_code',
                    ])
                    if registration is not None:
                        try:
                            snapshot_order_tax(order, registration)
                        except (GSTConfigurationError, ValueError) as exc:
                            logger.warning(
                                'GST snapshot skipped for order %s: %s',
                                order.order_number, exc,
                            )
                except (GSTConfigurationError, ValueError) as exc:
                    logger.warning(
                        'GST setup incomplete for order %s; payment will continue: %s',
                        order.order_number, exc,
                    )

            cashfree_order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
            order.cashfree_order_id = cashfree_order_id
            order.save(update_fields=['cashfree_order_id'])

            try:
                payment_link = _create_cashfree_payment_link(order, request)
            except PaymentGatewayError as exc:
                logger.error(
                    'Cashfree payment link creation failed for order %s: %s',
                    order.order_number, exc,
                )
                order.payment_status = 'failed'
                order.save(update_fields=['payment_status'])
                messages.error(
                    request,
                    'We could not start the payment right now. '
                    'Your cart is safe — please try again.',
                )
                return redirect('checkout')

            Cart.objects.filter(user=request.user).update(status='converted')
            cart_items.delete()
            return redirect(payment_link)
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        default_addr = saved_addresses.filter(is_default=True).first()
        if default_addr:
            data = {
                'shipping_address': f"{default_addr.full_name}, {default_addr.address_line1}, {default_addr.address_line2}".rstrip(', '),
                'shipping_city': default_addr.city,
                'shipping_state': default_addr.state,
                'shipping_zipcode': default_addr.pincode,
                'shipping_country': default_addr.country,
            }
            form = CheckoutForm(initial=data)
            default_addr_id = default_addr.id
        else:
            form = CheckoutForm()
            default_addr_id = None

    return render(request, 'store/checkout.html', {
        'cart_items': cart_items,
        'total': total,
        'total_mrp': total_mrp,
        'total_discount': total_discount,
        'shipping_charge': Decimal('0.00'),
        'item_details': item_details,
        'form': form,
        'saved_addresses': saved_addresses,
        'default_addr_id': default_addr_id if request.method == 'GET' else None,
        'cart_count': cart_items.count(),
    })


def _run_post_payment_tasks(order):
    """Run payment confirmation tasks without blocking the response."""
    def _tasks():
        try:
            from django.db import connection
            connection.close()
            fresh_order = Order.objects.get(pk=order.pk)
            try:
                from .services.gst import generate_invoice_for_order

                generate_invoice_for_order(fresh_order)
            except Exception:
                logger.exception(
                    'GST invoice generation failed for confirmed order %s',
                    fresh_order.order_number,
                )
            try:
                order_confirmed.send(sender=Order, order=fresh_order)
            except Exception as e:
                logger.error('Post-payment signal failed for %s: %s', order.order_number, str(e), exc_info=True)
        except Exception as e:
            logger.error('Post-payment background task failed: %s', str(e), exc_info=True)

    transaction.on_commit(lambda: threading.Thread(target=_tasks, daemon=True).start())


@csrf_exempt
def payment_success(request):
    """Handle both the customer return URL and Cashfree server notifications.

    The returned order is the single source of truth: the payment is only
    marked completed after Cashfree reports ``PAID`` for that order.
    """
    is_webhook = request.method == 'POST'
    cashfree_order_id = _cashfree_order_id_from_request(request)

    if not cashfree_order_id:
        if is_webhook:
            return JsonResponse({'status': 'ignored', 'reason': 'missing order id'})
        return redirect('home')

    try:
        order = Order.objects.get(cashfree_order_id=cashfree_order_id)
    except Order.DoesNotExist:
        logger.warning('Payment callback for unknown Cashfree order %s', cashfree_order_id)
        if is_webhook:
            return JsonResponse({'status': 'ignored', 'reason': 'unknown order'})
        messages.error(
            request,
            'We could not find this payment. If money was debited, please contact support.',
        )
        return redirect('home')

    # Cashfree may call the return URL and the webhook; only confirm once.
    if order.payment_status == 'completed':
        if is_webhook:
            return JsonResponse({'status': 'ok'})
        return redirect('order_success', order_number=order.order_number)

    attempts = 1 if is_webhook else 4
    status_response = None
    last_error = None
    for attempt in range(attempts):
        try:
            status_response = _fetch_cashfree_order_status(cashfree_order_id)
            last_error = None
        except Exception as exc:  # network errors, bad JSON, gateway errors
            last_error = exc
            status_response = None
            logger.warning(
                'Cashfree status check failed for %s (attempt %s/%s): %s',
                cashfree_order_id, attempt + 1, attempts, exc,
            )

        if status_response:
            current_status = str(status_response.get('orderStatus') or '').strip().upper()
            if current_status in CASHFREE_PAID_STATUSES or current_status in CASHFREE_FAILED_STATUSES:
                break
        if attempt < attempts - 1:
            time.sleep(2)

    if status_response is None:
        # Never mark a possibly-successful payment as failed just because the
        # status API was temporarily unavailable.
        logger.error(
            'Could not verify payment for Cashfree order %s: %s',
            cashfree_order_id, last_error,
        )
        if is_webhook:
            return JsonResponse({'status': 'error', 'reason': 'verification unavailable'})
        messages.warning(
            request,
            'We could not confirm your payment right now. If money was debited, '
            'your order will be confirmed automatically. Please check your orders shortly.',
        )
        return redirect('order_success', order_number=order.order_number)

    payment_status = str(status_response.get('orderStatus') or '').strip().upper()

    if payment_status in CASHFREE_PAID_STATUSES:
        confirmed_order, newly_confirmed = _confirm_order_payment(order, status_response)
        if confirmed_order.status == 'cancelled':
            from .services.order_cancellation import refund_cancelled_order

            confirmed_order = refund_cancelled_order(confirmed_order)
            logger.info(
                'Late Cashfree payment for cancelled order %s; refund status %s',
                confirmed_order.order_number, confirmed_order.refund_status,
            )
            if is_webhook:
                return JsonResponse({'status': 'refund_initiated'})
            messages.info(
                request,
                'Your payment was received after the order was cancelled. '
                'A refund has been initiated automatically.',
            )
            return redirect(
                'order_success', order_number=confirmed_order.order_number
            )
        if newly_confirmed:
            _generate_confirmed_gst_invoice(confirmed_order, request)
            _run_post_payment_tasks(confirmed_order)
        logger.info(
            'Cashfree payment confirmed for order %s (%s)',
            confirmed_order.order_number, cashfree_order_id,
        )
        if is_webhook:
            return JsonResponse({'status': 'ok'})
        messages.success(request, 'Payment successful! Your order has been confirmed.')
        return redirect('order_success', order_number=confirmed_order.order_number)

    if payment_status in CASHFREE_FAILED_STATUSES:
        order.cashfree_payment_status = payment_status.lower()
        if order.payment_status != 'completed':
            order.payment_status = 'failed'
        order.save(update_fields=['cashfree_payment_status', 'payment_status'])
        logger.warning(
            'Cashfree payment not completed for %s: %s',
            cashfree_order_id, status_response,
        )
        if is_webhook:
            return JsonResponse({'status': 'ok'})
        messages.error(
            request,
            'The payment was not completed. You can retry the payment from your order.',
        )
        return redirect('order_success', order_number=order.order_number)

    # Still pending (e.g. bank confirmation delay) — leave the order pending.
    order.cashfree_payment_status = payment_status.lower() or order.cashfree_payment_status
    order.save(update_fields=['cashfree_payment_status'])
    logger.info(
        'Cashfree payment still pending for %s: %s',
        cashfree_order_id, status_response,
    )
    if is_webhook:
        return JsonResponse({'status': 'pending'})
    messages.info(
        request,
        'Your payment is still being processed. This page will update once the payment is confirmed.',
    )
    return redirect('order_success', order_number=order.order_number)


def _generate_confirmed_gst_invoice(order, request):
    from .services.gst import generate_invoice_for_order

    try:
        generate_invoice_for_order(order)
    except Exception:
        logger.exception(
            'GST invoice generation failed for confirmed order %s',
            order.order_number,
        )
        messages.warning(
            request,
            'Payment succeeded. Your GST invoice will be available shortly.',
        )


@login_required
def order_success(request, order_number):
    order = get_object_or_404(Order.objects.prefetch_related('items__product', 'items__variant'), order_number=order_number, user=request.user)
    invoice = order.gst_invoices.first()
    tracking_steps = ['order_placed', 'payment_confirmed', 'shipment_created', 'picked_up', 'in_transit', 'out_for_delivery', 'delivered']
    current_step = 0
    status_order = ['', 'shipment_created', 'picked_up', 'in_transit', 'out_for_delivery', 'delivered']
    if order.shipping_status in status_order:
        current_step = status_order.index(order.shipping_status)
    elif order.status == 'delivered':
        current_step = 6
    elif order.payment_status == 'completed':
        current_step = 1
    return render(request, 'store/order_success.html', {
        'order': order,
        'invoice': invoice,
        'tracking_steps': tracking_steps,
        'current_step': current_step,
    })


@login_required
@require_POST
def cancel_order(request, order_number):
    """Cancel a customer order and automatically start its refund."""
    from .services.order_cancellation import (
        OrderCancellationError,
        cancel_order as cancel_order_service,
    )

    order = get_object_or_404(
        Order, order_number=order_number, user=request.user
    )
    reason = (request.POST.get('reason') or '').strip()[:500]

    try:
        result = cancel_order_service(order, reason=reason, user=request.user)
    except OrderCancellationError as exc:
        messages.error(request, str(exc))
    else:
        refund_status = result['refund_status']
        if refund_status == 'completed':
            messages.success(
                request,
                'Your order has been cancelled and your refund has been processed.',
            )
        elif refund_status == 'pending':
            messages.success(
                request,
                'Your order has been cancelled. Your refund is being processed '
                'by Cashfree and will reach you shortly.',
            )
        elif refund_status == 'processing':
            messages.success(
                request,
                'Your order has been cancelled and your refund has been initiated.',
            )
        elif refund_status == 'failed':
            messages.warning(
                request,
                'Your order has been cancelled, but the automatic refund could '
                'not be started. Our team will process it manually.',
            )
        else:
            messages.success(request, 'Your order has been cancelled.')

    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect('order_success', order_number=order.order_number)


@login_required
@require_POST
def payment_retry(request, order_number):
    """Start a fresh Cashfree payment attempt for an unpaid order."""
    order = get_object_or_404(Order, order_number=order_number, user=request.user)

    if order.payment_status == 'completed':
        messages.info(request, 'This order is already paid.')
        return redirect('order_success', order_number=order.order_number)
    if order.status in ('cancelled', 'returned'):
        messages.error(request, 'This order can no longer be paid for.')
        return redirect('order_success', order_number=order.order_number)

    # A fresh gateway order ID avoids collisions with a previous attempt.
    order.cashfree_order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
    order.cashfree_payment_session_id = ''
    order.cashfree_payment_status = ''
    order.payment_status = 'pending'
    order.save(update_fields=[
        'cashfree_order_id', 'cashfree_payment_session_id',
        'cashfree_payment_status', 'payment_status',
    ])

    try:
        payment_link = _create_cashfree_payment_link(order, request)
    except PaymentGatewayError as exc:
        logger.error(
            'Cashfree retry payment link failed for order %s: %s',
            order.order_number, exc,
        )
        messages.error(request, 'We could not start the payment. Please try again.')
        return redirect('order_success', order_number=order.order_number)

    return redirect(payment_link)


def track_order(request, order_number):
    order = get_object_or_404(Order.objects.prefetch_related('items__product', 'items__variant'), order_number=order_number)
    shipment_data = None
    if order.shipment_id or order.awb_code:
        try:
            shipment_data = sync_tracking_status(order)
        except Exception as e:
            logger.error('Track sync failed for %s: %s', order_number, str(e))

    is_delivered = order.shipping_status == 'delivered' or order.status == 'delivered'

    tracking_steps = [
        {'key': 'order_placed', 'label': 'Order Placed', 'done': True},
        {'key': 'payment_confirmed', 'label': 'Payment Confirmed', 'done': order.payment_status == 'completed'},
        {'key': 'shipment_created', 'label': 'Shipment Created', 'done': is_delivered or order.shipping_status in ('shipment_created', 'picked_up', 'in_transit', 'out_for_delivery', 'delivered')},
        {'key': 'picked_up', 'label': 'Picked Up', 'done': is_delivered or order.shipping_status in ('picked_up', 'in_transit', 'out_for_delivery', 'delivered')},
        {'key': 'in_transit', 'label': 'In Transit', 'done': is_delivered or order.shipping_status in ('in_transit', 'out_for_delivery', 'delivered')},
        {'key': 'out_for_delivery', 'label': 'Out For Delivery', 'done': is_delivered or order.shipping_status in ('out_for_delivery', 'delivered')},
        {'key': 'delivered', 'label': 'Delivered', 'done': is_delivered},
    ]

    # Drive the animated tracker: the furthest completed step is the truck's
    # position, and everything before it is shown as completed.
    last_done_index = -1
    for index, step in enumerate(tracking_steps):
        step['current'] = False
        if step['done']:
            last_done_index = index
    if last_done_index >= 0:
        tracking_steps[last_done_index]['current'] = True

    progress_percent = 0
    if last_done_index > 0 and len(tracking_steps) > 1:
        progress_percent = round(
            last_done_index / (len(tracking_steps) - 1) * 100
        )

    return render(request, 'store/track_order.html', {
        'order': order,
        'tracking_steps': tracking_steps,
        'shipment_data': shipment_data,
        'is_delivered': is_delivered,
        'current_step_label': (
            tracking_steps[last_done_index]['label']
            if last_done_index >= 0 else 'Order received'
        ),
        'progress_percent': progress_percent,
    })


@csrf_exempt
def shiprocket_webhook(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        payload = json.loads(request.body)
        event = payload.get('event', '')
        order_number = payload.get('order_id', '')
        shipment_data = payload.get('data', {})
        if not order_number:
            order_number = shipment_data.get('order_id', '')
        if order_number:
            order = Order.objects.filter(order_number=order_number).first()
            if order:
                status_map = {
                    'shipment_created': 'shipment_created',
                    'picked_up': 'picked_up',
                    'in_transit': 'in_transit',
                    'out_for_delivery': 'out_for_delivery',
                    'delivered': 'delivered',
                    'rto': 'rto',
                    'cancelled': 'cancelled',
                }
                new_status = status_map.get(event, '')
                if new_status:
                    order.shipping_status = new_status
                    order.shiprocket_response = json.dumps(payload)
                    if new_status == 'delivered':
                        order.status = 'delivered'
                    order.save()
                    logger.info('Webhook: Order %s status -> %s', order_number, new_status)
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        logger.error('Webhook error: %s', str(e))
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def add_to_wishlist(request, product_id):
    product = get_object_or_404(Product, id=product_id, is_active=True)
    wishlist_item, created = Wishlist.objects.get_or_create(
        user=request.user,
        product=product
    )
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok', 'created': created})
    if created:
        messages.success(request, f'{product.name} added to your wishlist!')
    else:
        messages.info(request, f'{product.name} is already in your wishlist!')
    return redirect('product_detail', product_id=product_id)


@login_required
def remove_from_wishlist(request, product_id):
    product = get_object_or_404(Product, id=product_id)
    Wishlist.objects.filter(user=request.user, product=product).delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})
    messages.success(request, f'{product.name} removed from your wishlist!')
    return redirect('wishlist')


@login_required
def wishlist(request):
    products = [item.product for item in get_user_wishlist_items(request.user)]
    return render(request, 'store/wishlist.html', {'wishlist_products': products})


@login_required
def add_review(request, product_id):
    product = get_object_or_404(Product, id=product_id, is_active=True)
    has_purchased = OrderItem.objects.filter(
        order__user=request.user,
        order__status='delivered',
        product=product
    ).exists()
    if not has_purchased:
        messages.error(request, 'You can only review products you have purchased!')
        return redirect('product_detail', product_id=product_id)
    existing_review = Review.objects.filter(product=product, user=request.user).first()
    if request.method == 'POST':
        form = ReviewForm(request.POST, instance=existing_review)
        if form.is_valid():
            review = form.save(commit=False)
            review.product = product
            review.user = request.user
            review.save()
            messages.success(request, 'Thank you for your review!')
            return redirect('product_detail', product_id=product_id)
    else:
        form = ReviewForm(instance=existing_review)
    return render(request, 'store/add_review.html', {
        'form': form,
        'product': product,
        'existing_review': existing_review,
    })


def contact(request):
    if request.method == 'POST':
        form = ContactForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Thank you for your message! We will get back to you soon.')
            return redirect('contact')
    else:
        form = ContactForm()
    return render(request, 'store/contact.html', {'form': form})


def forgot_password(request):
    if request.method == 'POST':
        form = ForgotPasswordForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            User = get_user_model()
            try:
                user = User.objects.get(email=email)
                token = default_token_generator.make_token(user)
                uid = urlsafe_base64_encode(force_bytes(user.pk))
                reset_url = request.build_absolute_uri(
                    reverse('reset_password', kwargs={'uidb64': uid, 'token': token})
                )
                subject = 'Password Reset Request'
                html_content = render_to_string('store/email/password_reset_email.html', {
                    'user': user,
                    'reset_url': reset_url,
                })
                text_content = strip_tags(html_content)
                email_msg = EmailMultiAlternatives(
                    subject=subject,
                    body=text_content,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[user.email],
                )
                email_msg.attach_alternative(html_content, 'text/html')
                email_msg.send()
            except User.DoesNotExist:
                pass
            messages.success(request, 'If an account with that email exists, a password reset link has been sent.')
            return redirect('login')
    else:
        form = ForgotPasswordForm()
    return render(request, 'store/forgot_password.html', {'form': form})


def reset_password(request, uidb64, token):
    User = get_user_model()
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is None or not default_token_generator.check_token(user, token):
        messages.error(request, 'The password reset link is invalid or has expired.')
        return redirect('forgot_password')

    if request.method == 'POST':
        form = ResetPasswordForm(request.POST)
        if form.is_valid():
            user.set_password(form.cleaned_data['new_password'])
            user.save()
            messages.success(request, 'Password has been reset successfully. Please log in.')
            return redirect('login')
    else:
        form = ResetPasswordForm()
    return render(request, 'store/reset_password.html', {'form': form})


def search_results(request):
    query = request.GET.get('q', '')
    products = Product.objects.filter(is_active=True).select_related(
        'brand_ref',
        'sub_category__main_category',
    ).prefetch_related(
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
        Prefetch('variant_images', queryset=ProductImage.objects.all()),
    )
    if query:
        products = products.filter(
            Q(name__icontains=query) |
            Q(description__icontains=query) |
            Q(brand_ref__name__icontains=query)
        )
    # Pre-compute product data
    product_items = []
    products = list(products)
    all_variants = []
    for p in products:
        all_variants.extend(p.variants.all())
    v_store_stock = get_variants_store_stock_batch(all_variants)
    for p in products:
        primary_image = p.primary_image

        all_images = []
        for vi in p.variant_images.all():
            if vi.image:
                all_images.append(vi.image.url)
            elif vi.image_url:
                all_images.append(vi.image_url)
        for v in p.variants.all():
            if v.image:
                all_images.append(v.image.url)
        if p.image:
            all_images.append(p.image.url)
        if p.image_url:
            for url in p.image_url.split('|'):
                url = url.strip()
                if url:
                    all_images.append(url)
        hover_image = all_images[1] if len(all_images) > 1 else ''

        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in p.variants.all())
        variant_prices = [v.price for v in p.variants.all()]
        variant_mrps = [v.mrp for v in p.variants.all()]
        min_price_val = min(variant_prices) if variant_prices else p.price
        max_price_val = max(variant_prices) if variant_prices else p.price
        effective_mrp = max(variant_mrps) if variant_mrps else p.mrp
        discount_pct = int(((float(effective_mrp) - float(min_price_val)) / float(effective_mrp)) * 100) if float(effective_mrp) > 0 else 0
        colors = []
        seen_ids = set()
        for v in p.variants.all():
            if v.color and v.color_id not in seen_ids:
                seen_ids.add(v.color_id)
                colors.append({'name': v.color.name, 'hex': v.color.hex_code})
        product_items.append({
            'id': p.id,
            'name': p.name,
            'slug': p.slug,
            'brand': p.brand_ref.name if p.brand_ref else '',
            'min_price': float(min_price_val),
            'max_price': float(max_price_val),
            'effective_mrp': effective_mrp,
            'discount_percent': discount_pct,
            'total_stock': total_stock,
            'primary_image': primary_image,
            'hover_image': hover_image,
            'colors': colors,
        })
    return render(request, 'store/search_results.html', {
        'product_items': product_items,
        'query': query,
        'results_count': len(product_items),
    })


@login_required
def profile(request):
    section = request.GET.get('section', 'dashboard')
    # Map URL names to sections
    url_name = request.resolver_match.url_name if request.resolver_match else ''
    section_map = {
        'profile_wishlist': 'wishlist',
        'profile_orders': 'orders',
        'profile_addresses': 'addresses',
        'profile_wallet': 'wallet',
        'profile_refer': 'refer',
        'profile_help': 'help',
        'profile_change_password': 'change_password',
    }
    if url_name in section_map:
        section = section_map[url_name]
    user = request.user
    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    wallet, _ = Wallet.objects.get_or_create(user=user)
    referral_code, _ = ReferralCode.objects.get_or_create(user=user)

    # ── DASHBOARD ──
    orders_count = Order.objects.filter(user=user).count()
    pending_orders = Order.objects.filter(user=user, status__in=['pending', 'confirmed', 'processing']).count()
    delivered_orders = Order.objects.filter(user=user, status='delivered').count()
    wishlist_count = get_user_wishlist_count(user)
    address_count = Address.objects.filter(user=user).count()
    referral_earnings = referral_code.total_earnings

    # ── PERSONAL DETAILS ──
    personal_form = UserProfileForm(instance=profile_obj, user=user)
    if request.method == 'POST' and request.POST.get('form') == 'personal':
        personal_form = UserProfileForm(request.POST, request.FILES, instance=profile_obj, user=user)
        if personal_form.is_valid():
            personal_form.save()
            messages.success(request, 'Profile updated successfully!')
            return redirect(f'{reverse("profile")}?section=personal')

    # ── ORDERS ──
    orders = Order.objects.filter(user=user).prefetch_related(
        Prefetch('items', queryset=OrderItem.objects.select_related('product', 'variant__color', 'variant__size')),
        Prefetch('return_requests', queryset=ReturnRequest.objects.order_by('-created_at')),
    ).order_by('-created_at')

    # ── WISHLIST ──
    wishlist_items = get_user_wishlist_items(user)
    wishlist_products = []
    for w in wishlist_items:
        p = w.product
        primary_img = p.variant_images.filter(is_primary=True).first()
        img_url = primary_img.image.url if primary_img and primary_img.image else (primary_img.image_url if primary_img and primary_img.image_url else '')
        price = p.variants.filter(is_active=True).aggregate(Min('price'))['price__min'] or p.price
        in_stock = p.variants.filter(is_active=True, stock__gt=0).exists()
        wishlist_products.append({
            'id': p.id,
            'name': p.name,
            'image': img_url,
            'price': price,
            'in_stock': in_stock,
            'slug': p.slug,
        })

    # ── ADDRESSES ──
    addresses = Address.objects.filter(user=user)
    address_form = AddressForm()
    if request.method == 'POST' and request.POST.get('form') == 'address_add':
        address_form = AddressForm(request.POST)
        if address_form.is_valid():
            addr = address_form.save(commit=False)
            addr.user = user
            if addr.is_default:
                Address.objects.filter(user=user).update(is_default=False)
            addr.save()
            messages.success(request, 'Address added successfully!')
            return redirect(f'{reverse("profile")}?section=addresses')

    if request.method == 'POST' and request.POST.get('form') == 'address_edit':
        addr_id = request.POST.get('address_id')
        addr = get_object_or_404(Address, id=addr_id, user=user)
        address_form = AddressForm(request.POST, instance=addr)
        if address_form.is_valid():
            a = address_form.save(commit=False)
            if a.is_default:
                Address.objects.filter(user=user).exclude(id=addr_id).update(is_default=False)
            a.save()
            messages.success(request, 'Address updated!')
            return redirect(f'{reverse("profile")}?section=addresses')

    # ── WALLET ──
    wallet_transactions = wallet.transactions.all()[:20]

    # ── REFER ──
    referrals = referral_code.referrals.select_related('referred_user').order_by('-created_at')[:20]
    base_url = request.build_absolute_uri('/').rstrip('/')
    referral_link = f'{base_url}/signup/?ref={referral_code.code}'

    # ── SUPPORT TICKETS ──
    support_tickets = SupportTicket.objects.filter(user=user).order_by('-created_at')
    if request.method == 'POST' and request.POST.get('form') == 'support':
        try:
            SupportTicket.objects.create(
                user=user,
                category=request.POST.get('category'),
                subject=request.POST.get('subject'),
                message=request.POST.get('message'),
                order_id=request.POST.get('order_id') or None,
            )
            messages.success(request, 'Ticket created! We will get back to you soon.')
            return redirect(f'{reverse("profile")}?section=help')
        except Exception:
            messages.error(request, 'Failed to create ticket. Please try again.')

    # ── CHANGE PASSWORD ──
    password_form = ChangePasswordForm()
    if request.method == 'POST' and request.POST.get('form') == 'password':
        password_form = ChangePasswordForm(request.POST)
        if password_form.is_valid():
            if user.check_password(password_form.cleaned_data['current_password']):
                user.set_password(password_form.cleaned_data['new_password'])
                user.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Password changed successfully!')
                return redirect(f'{reverse("profile")}?section=change_password')
            else:
                messages.error(request, 'Current password is incorrect.')

    ctx = {
        'active_section': section,
        'profile': profile_obj,
        'wallet': wallet,
        'wallet_transactions': wallet_transactions,
        'referral_code': referral_code,
        'referrals': referrals,
        'referral_link': referral_link,
        'personal_form': personal_form,
        'address_form': address_form,
        'addresses': addresses,
        'password_form': password_form,
        'orders': orders,
        'wishlist_products': wishlist_products,
        'support_tickets': support_tickets,
        'orders_count': orders_count,
        'pending_orders': pending_orders,
        'delivered_orders': delivered_orders,
        'wishlist_count': wishlist_count,
        'address_count': address_count,
        'referral_earnings': referral_earnings,
    }
    return render(request, 'store/profile_dashboard.html', ctx)


@login_required
def address_delete(request, address_id):
    if request.method == 'POST':
        addr = get_object_or_404(Address, id=address_id, user=request.user)
        addr.delete()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'error': 'POST required'}, status=405)


@login_required
def address_set_default(request, address_id):
    if request.method == 'POST':
        Address.objects.filter(user=request.user).update(is_default=False)
        addr = get_object_or_404(Address, id=address_id, user=request.user)
        addr.is_default = True
        addr.save()
        return JsonResponse({'status': 'ok'})
    return JsonResponse({'error': 'POST required'}, status=405)


def get_wishlist_count(request):
    return JsonResponse({'count': get_user_wishlist_count(request.user)})


def brand_list(request):
    brands = Brand.objects.filter(is_active=True).annotate(
        product_count=Count('products', filter=Q(products__is_active=True))
    ).order_by('name')

    base_url = request.build_absolute_uri('/').rstrip('/')
    breadcrumb_items = [
        {'name': 'Home', 'url': base_url + reverse('home')},
        {'name': 'Brands', 'url': base_url + reverse('brand_list')},
    ]

    return render(request, 'store/brand_list.html', {
        'brands': brands,
        'page_title': 'All Brands',
        'seo_breadcrumb_schema': build_breadcrumb_schema(breadcrumb_items),
        'seo_canonical': clean_canonical_url(request),
    })


def brand_detail(request, slug):
    brand = get_object_or_404(Brand, slug=slug, is_active=True)

    # ── Filters ──
    main_category_filter = request.GET.get('main_category')
    sub_category_filter = request.GET.get('category')
    gender_filter = request.GET.get('gender')
    size_filter = request.GET.get('size')
    color_filter = request.GET.get('color')
    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')
    sort_by = request.GET.get('sort')

    products = Product.objects.filter(
        brand_ref=brand, is_active=True,
    ).prefetch_related(
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
        Prefetch('variant_images', queryset=ProductImage.objects.all()),
    ).select_related('brand_ref')

    if main_category_filter:
        products = products.filter(sub_category__main_category_id=main_category_filter)
    if sub_category_filter:
        products = products.filter(sub_category_id=sub_category_filter)
    if gender_filter:
        products = products.filter(gender=gender_filter)

    variant_q = Q()
    has_variant_filter = False
    if size_filter:
        variant_q &= Q(variants__size__name__iexact=size_filter)
        has_variant_filter = True
    if color_filter:
        products = products.filter(
            Q(variants__color__name__iexact=color_filter) | Q(color__iexact=color_filter)
        ).distinct()
        has_variant_filter = True
    if min_price:
        variant_q &= Q(variants__price__gte=Decimal(min_price))
        has_variant_filter = True
    if max_price:
        variant_q &= Q(variants__price__lte=Decimal(max_price))
        has_variant_filter = True

    if has_variant_filter:
        products = products.filter(variant_q, variants__is_active=True).distinct()

    if not sort_by:
        sort_by = 'newest'
    if sort_by == 'price_low':
        products = products.annotate(sort_price=Min('variants__price', filter=Q(variants__is_active=True)))
        products = products.order_by('sort_price')
    elif sort_by == 'price_high':
        products = products.annotate(sort_price=Min('variants__price', filter=Q(variants__is_active=True)))
        products = products.order_by('-sort_price')
    elif sort_by == 'newest':
        products = products.order_by('-created_at')
    elif sort_by == 'name':
        products = products.order_by('name')
    elif sort_by == 'discount':
        products = products.order_by('-discount')

    product_items = []
    products = list(products)
    all_variants = []
    for p in products:
        all_variants.extend(p.variants.all())
    v_store_stock = get_variants_store_stock_batch(all_variants)
    for p in products:
        primary_image = p.primary_image

        all_images = []
        for vi in p.variant_images.all():
            if vi.image:
                all_images.append(vi.image.url)
            elif vi.image_url:
                all_images.append(vi.image_url)
        for v in p.variants.all():
            if v.image:
                all_images.append(v.image.url)
        if p.image:
            all_images.append(p.image.url)
        if p.image_url:
            for url in p.image_url.split('|'):
                url = url.strip()
                if url:
                    all_images.append(url)

        hover_image = all_images[1] if len(all_images) > 1 else ''

        colors = []
        seen_color_ids = set()
        for v in p.variants.all():
            if v.color and v.color_id not in seen_color_ids:
                seen_color_ids.add(v.color_id)
                colors.append({'name': v.color.name, 'hex': v.color.hex_code})

        variant_prices = [v.price for v in p.variants.all()]
        variant_mrps = [v.mrp for v in p.variants.all()]
        min_price_val = min(variant_prices) if variant_prices else p.price
        max_price_val = max(variant_prices) if variant_prices else p.price
        effective_mrp = max(variant_mrps) if variant_mrps else p.mrp
        discount_pct = int(((float(effective_mrp) - float(min_price_val)) / float(effective_mrp)) * 100) if float(effective_mrp) > 0 else 0
        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in p.variants.all())

        product_items.append({
            'id': p.id,
            'name': p.name,
            'slug': p.slug,
            'brand': p.brand_ref.name if p.brand_ref else '',
            'min_price': min_price_val,
            'max_price': max_price_val,
            'effective_mrp': effective_mrp,
            'discount_percent': discount_pct,
            'total_stock': total_stock,
            'primary_image': primary_image,
            'hover_image': hover_image,
            'colors': colors,
        })

    # ── Filter sidebar data ──
    brand_products_base = Product.objects.filter(brand_ref=brand, is_active=True)
    main_categories = MainCategory.objects.filter(
        is_active=True, subcategories__products__in=brand_products_base
    ).distinct().order_by('sort_order', 'name')
    subcategories = SubCategory.objects.filter(
        is_active=True, products__in=brand_products_base
    ).distinct().order_by('sort_order', 'name')
    if main_category_filter:
        subcategories = subcategories.filter(main_category_id=main_category_filter)
    sizes = Size.objects.filter(
        variants__product__in=brand_products_base, variants__is_active=True
    ).distinct().order_by('sort_order')
    colors_qs = Color.objects.filter(
        variants__product__in=brand_products_base, variants__is_active=True
    ).distinct().order_by('sort_order')
    legacy_color_names = brand_products_base.exclude(color='').values_list('color', flat=True).distinct().order_by('color')
    legacy_color_set = set()
    legacy_colors = []
    for c in legacy_color_names:
        if c not in legacy_color_set:
            legacy_color_set.add(c)
            legacy_colors.append({
                'name': c,
                'hex': resolve_color_hex(c),
            })

    base_url = request.build_absolute_uri('/').rstrip('/')
    breadcrumb_items = [
        {'name': 'Home', 'url': base_url + reverse('home')},
        {'name': 'Brands', 'url': base_url + reverse('brand_list')},
        {'name': brand.name, 'url': ''},
    ]

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if is_ajax:
        data = []
        for item in product_items:
            data.append({
                'id': item['id'],
                'name': item['name'],
                'slug': item['slug'],
                'brand': item['brand'],
                'price': float(item['min_price']),
                'max_price': float(item['max_price']) if item['max_price'] != item['min_price'] else None,
                'mrp': float(item['effective_mrp']),
                'discount': item['discount_percent'],
                'image': item['primary_image'] or '',
                'hover_image': item['hover_image'],
                'colors': item['colors'],
                'total_stock': item['total_stock'],
            })
        subcats_data = [{'id': sc.id, 'name': sc.name, 'main_category_id': sc.main_category_id} for sc in subcategories]
        main_cats_data = [{'id': mc.id, 'name': mc.name} for mc in main_categories]
        return JsonResponse({
            'products': data,
            'count': len(data),
            'num_pages': 1,
            'current_page': 1,
            'subcategories': subcats_data,
            'main_categories': main_cats_data,
        })

    return render(request, 'store/brand_detail.html', {
        'brand': brand,
        'product_items': product_items,
        'main_categories': main_categories,
        'subcategories': subcategories,
        'sizes': sizes,
        'colors': colors_qs,
        'legacy_colors': legacy_colors,
        'genders': GENDER_CHOICES,
        'selected_main_category': main_category_filter,
        'selected_category': sub_category_filter,
        'selected_gender': gender_filter,
        'selected_size': size_filter,
        'selected_color': color_filter,
        'selected_sort': sort_by,
        'page_title': brand.name,
        'seo_brand_schema': build_brand_schema(brand, request),
        'seo_item_list_schema': build_item_list_schema(product_items, f'{brand.name} products', request),
        'seo_breadcrumb_schema': build_breadcrumb_schema(breadcrumb_items),
        'seo_canonical': clean_canonical_url(request),
    })


@login_required
def download_invoice(request, order_number):
    order = get_object_or_404(Order, order_number=order_number, user=request.user)
    invoice = order.gst_invoices.prefetch_related('lines').first()
    if invoice is None:
        # GST configuration may have been completed after the payment. Try
        # generating the invoice again before giving up.
        try:
            from .services.gst import generate_invoice_for_order

            invoice = generate_invoice_for_order(order)
        except Exception as exc:
            logger.exception(
                'Invoice generation on demand failed for order %s: %s',
                order.order_number,
                exc,
            )
            # Shiprocket already generated an invoice when the shipment was
            # booked. Use it when local GST configuration is incomplete so an
            # older paid order still has a downloadable invoice.
            shiprocket_invoice_url = (order.invoice_url or '').strip()
            if shiprocket_invoice_url:
                return redirect(shiprocket_invoice_url)
            return JsonResponse(
                {'detail': 'A GST invoice has not been generated for this order yet.'},
                status=409,
            )

    html = render_to_string('store/invoice.html', {
        'order': order,
        'invoice': invoice,
        # Customer details stay stored on the invoice but are not printed on
        # the copy delivered to the customer.
        'show_customer_details': False,
    })
    response = HttpResponse(html, content_type='text/html; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="invoice_{invoice.invoice_number.replace("/", "-")}.html"'
    )
    return response


def gender_section(request, gender):
    gender_map = dict(GENDER_CHOICES)
    if gender not in gender_map:
        raise Http404
    gender_display = gender_map[gender]

    # --- filter params ---
    selected_main_category = request.GET.get('main_category', '')
    selected_brand = request.GET.get('brand', '')
    selected_size = request.GET.get('size', '')
    selected_color = request.GET.get('color', '')
    selected_sort = request.GET.get('sort', '')
    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')

    products_qs = Product.objects.filter(
        gender=gender, is_active=True,
    ).select_related(
        'brand_ref',
        'sub_category__main_category',
    ).prefetch_related(
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
        Prefetch('variant_images', queryset=ProductImage.objects.all()),
    )

    if selected_main_category:
        products_qs = products_qs.filter(sub_category__main_category_id=selected_main_category)
    if selected_brand:
        products_qs = products_qs.filter(brand_ref__name=selected_brand)
    if selected_size:
        products_qs = products_qs.filter(variants__size__name=selected_size, variants__is_active=True)
    if selected_color:
        products_qs = products_qs.filter(variants__color__name=selected_color, variants__is_active=True)
    if min_price:
        products_qs = products_qs.filter(variants__price__gte=min_price)
    if max_price:
        products_qs = products_qs.filter(variants__price__lte=max_price)

    if selected_sort == 'price_low':
        products_qs = products_qs.order_by('variants__price')
    elif selected_sort == 'price_high':
        products_qs = products_qs.order_by('-variants__price')
    elif selected_sort == 'name':
        products_qs = products_qs.order_by('name')
    elif selected_sort == 'discount':
        products_qs = products_qs.order_by('-discount_percent')
    else:
        products_qs = products_qs.order_by('-created_at')

    products_qs = products_qs.distinct()

    gender_cats = MainCategory.objects.filter(
        is_active=True, subcategories__products__gender=gender,
        subcategories__products__is_active=True,
    ).distinct()
    ungendered_cats = MainCategory.objects.filter(
        is_active=True, subcategories__products__gender__in=['', 'unisex'],
        subcategories__products__is_active=True,
    ).distinct()
    seen = OrderedDict()
    for c in list(gender_cats) + list(ungendered_cats):
        seen[c.id] = c
    categories = list(seen.values())

    brands = Brand.objects.filter(
        is_active=True, products__gender=gender, products__is_active=True,
    ).annotate(
        product_count=Count('products', filter=Q(products__gender=gender, products__is_active=True)),
    ).filter(product_count__gt=0).order_by('name')

    product_items = []
    products = list(products_qs)
    all_variants = []
    for p in products:
        all_variants.extend(p.variants.all())
    v_store_stock = get_variants_store_stock_batch(all_variants)
    for p in products:
        primary_image = p.primary_image

        all_images = []
        for vi in p.variant_images.all():
            if vi.image:
                all_images.append(vi.image.url)
            elif vi.image_url:
                all_images.append(vi.image_url)
        for v in p.variants.all():
            if v.image:
                all_images.append(v.image.url)
        if p.image:
            all_images.append(p.image.url)
        if p.image_url:
            for url in p.image_url.split('|'):
                url = url.strip()
                if url:
                    all_images.append(url)
        hover_image = all_images[1] if len(all_images) > 1 else ''

        colors = []
        seen_color_ids = set()
        for v in p.variants.all():
            if v.color and v.color_id not in seen_color_ids:
                seen_color_ids.add(v.color_id)
                colors.append({'name': v.color.name, 'hex': v.color.hex_code})
        if not colors and p.color:
            colors.append({'name': p.color, 'hex': resolve_color_hex(p.color)})

        variant_prices = [v.price for v in p.variants.all()]
        variant_mrps = [v.mrp for v in p.variants.all()]
        min_price_val = min(variant_prices) if variant_prices else p.price
        max_price_val = max(variant_prices) if variant_prices else p.price
        effective_mrp = max(variant_mrps) if variant_mrps else p.mrp
        discount_pct = int(((float(effective_mrp) - float(min_price_val)) / float(effective_mrp)) * 100) if float(effective_mrp) > 0 else 0
        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in p.variants.all())

        product_items.append({
            'id': p.id,
            'name': p.name,
            'article': p.article,
            'slug': p.slug,
            'brand': p.brand_ref.name if p.brand_ref else '',
            'min_price': min_price_val,
            'max_price': max_price_val,
            'effective_mrp': effective_mrp,
            'discount_percent': discount_pct,
            'total_stock': total_stock,
            'primary_image': primary_image,
            'hover_image': hover_image,
            'colors': colors,
        })

    sidebar_brands = Brand.objects.filter(
        is_active=True, products__gender=gender, products__is_active=True,
    ).annotate(
        product_count=Count('products', filter=Q(products__gender=gender, products__is_active=True)),
    ).filter(product_count__gt=0).order_by('name')

    sidebar_gender_cats = MainCategory.objects.filter(
        is_active=True, subcategories__products__gender=gender,
        subcategories__products__is_active=True,
    ).distinct()
    sidebar_ungendered_cats = MainCategory.objects.filter(
        is_active=True, subcategories__products__gender__in=['', 'unisex'],
        subcategories__products__is_active=True,
    ).distinct()
    sidebar_seen = OrderedDict()
    for c in list(sidebar_gender_cats) + list(sidebar_ungendered_cats):
        sidebar_seen[c.id] = c
    main_categories_sidebar = list(sidebar_seen.values())

    sizes = Size.objects.filter(
        variants__product__gender=gender, variants__product__is_active=True,
        variants__is_active=True,
    ).distinct().order_by('sort_order')

    colors_qs = Color.objects.filter(
        variants__product__gender=gender, variants__product__is_active=True,
        variants__is_active=True,
    ).distinct().order_by('sort_order')

    base_url = request.build_absolute_uri('/').rstrip('/')
    breadcrumb_items = [
        {'name': 'Home', 'url': base_url + reverse('home')},
        {'name': f"{gender_display}'s Collection", 'url': ''},
    ]

    return render(request, 'store/gender_section.html', {
        'gender': gender,
        'gender_display': gender_display,
        'categories': categories,
        'brands': brands[:8],
        'product_items': product_items,
        'brands_sidebar': sidebar_brands,
        'main_categories_sidebar': main_categories_sidebar,
        'sizes': sizes,
        'colors': colors_qs,
        'selected_main_category': selected_main_category,
        'selected_brand': selected_brand,
        'selected_size': selected_size,
        'selected_color': selected_color,
        'selected_sort': selected_sort,
        'page_title': f"{gender_display}'s Collection",
        'seo_item_list_schema': build_item_list_schema(product_items, f"{gender_display}'s Collection", request),
        'seo_breadcrumb_schema': build_breadcrumb_schema(breadcrumb_items),
        'seo_canonical': clean_canonical_url(request),
    })


# ── Chatbot ──────────────────────────────────────────────────────────

def _store_contact_line():
    parts = []
    if getattr(settings, 'STORE_PHONE', ''):
        parts.append('Phone: ' + settings.STORE_PHONE)
    if getattr(settings, 'STORE_EMAIL', ''):
        parts.append('Email: ' + settings.STORE_EMAIL)
    if getattr(settings, 'STORE_HOURS', ''):
        parts.append('Hours: ' + settings.STORE_HOURS)
    if getattr(settings, 'STORE_ADDRESS', ''):
        parts.append('Address: ' + settings.STORE_ADDRESS)
    if parts:
        return 'You can reach us here:\n' + '\n'.join(parts) + '\nYou can also send a message from our Contact page.'
    return 'You can send us a message from the Contact page and our team will get back to you.'


def _chatbot_store_details():
    lines = []
    for label, name in (('Phone', 'STORE_PHONE'), ('Email', 'STORE_EMAIL'), ('Address', 'STORE_ADDRESS'),
                        ('Hours', 'STORE_HOURS')):
        value = getattr(settings, name, '')
        if value:
            lines.append('%s: %s' % (label, value))
    return '\n'.join(lines) if lines else '(no store details provided)'


def _faq_value(value):
    return value() if callable(value) else value


_FAQ_GREETING = 'Hello! Welcome to OWNEATMART. How can I help you today?'
_FAQ_SHOP = ('You can browse all our dry fruits and nuts from the Shop Categories page. '
             'Pick a category and a pack size, then add your choice to the cart.')
_FAQ_AVAILABLE = ('Please check the Shop Categories page to see what is available right now, '
                  'with prices and pack sizes.')
_FAQ_TEAM = ('For this, please contact our team from the Contact page with your order number. '
             'They will help you based on our current policy.')
_FAQ_QUALITY = ('Product details are on each product page. For questions about freshness, shelf life, '
                'storage or allergens, please contact our team from the Contact page.')

CHATBOT_FAQ = {
    'hi': _FAQ_GREETING, 'hello': _FAQ_GREETING, 'hey': _FAQ_GREETING,
    'good morning': _FAQ_GREETING, 'good evening': _FAQ_GREETING,
    'products': _FAQ_SHOP, 'product': _FAQ_SHOP, 'dry fruits': _FAQ_SHOP, 'dry fruit': _FAQ_SHOP,
    'nuts': _FAQ_SHOP, 'shop': _FAQ_SHOP, 'categories': _FAQ_SHOP, 'category': _FAQ_SHOP, 'catalog': _FAQ_SHOP,
    'almond': _FAQ_AVAILABLE, 'almonds': _FAQ_AVAILABLE, 'cashew': _FAQ_AVAILABLE, 'cashews': _FAQ_AVAILABLE,
    'walnut': _FAQ_AVAILABLE, 'walnuts': _FAQ_AVAILABLE, 'pistachio': _FAQ_AVAILABLE, 'pistachios': _FAQ_AVAILABLE,
    'raisin': _FAQ_AVAILABLE, 'raisins': _FAQ_AVAILABLE, 'dates': _FAQ_AVAILABLE, 'fig': _FAQ_AVAILABLE,
    'figs': _FAQ_AVAILABLE, 'anjeer': _FAQ_AVAILABLE, 'apricot': _FAQ_AVAILABLE, 'apricots': _FAQ_AVAILABLE,
    'prune': _FAQ_AVAILABLE, 'prunes': _FAQ_AVAILABLE, 'cranberries': _FAQ_AVAILABLE, 'seeds': _FAQ_AVAILABLE,
    'trail mix': _FAQ_AVAILABLE, 'gift': _FAQ_AVAILABLE, 'gifting': _FAQ_AVAILABLE, 'hamper': _FAQ_AVAILABLE,
    'new arrival': 'See the Latest additions on the home page, or open Shop Categories and sort by Newest.',
    'latest': 'See the Latest additions on the home page, or open Shop Categories and sort by Newest.',
    'trending': 'Open Shop Categories and sort by Popularity to see what other customers like.',
    'best seller': 'Open Shop Categories and sort by Popularity to see what other customers like.',
    'pack size': 'Products come in different pack sizes. Choose your pack size on the product page before adding to the cart.',
    'pack': 'Products come in different pack sizes. Choose your pack size on the product page before adding to the cart.',
    'weight': 'Products come in different pack sizes. Choose your pack size on the product page before adding to the cart.',
    'quantity': 'Products come in different pack sizes. Choose your pack size on the product page before adding to the cart.',
    'size': 'Products come in different pack sizes. Choose your pack size on the product page before adding to the cart.',
    'price': 'Prices are shown on every product page for each pack size. You can also sort by price on the Shop Categories page.',
    'cheap': 'You can sort products from low to high price on the Shop Categories page.',
    'budget': 'You can sort products from low to high price on the Shop Categories page.',
    'offer': 'Current offers, if any, are shown on the product pages and at checkout.',
    'discount': 'Current offers, if any, are shown on the product pages and at checkout.',
    'sale': 'Current offers, if any, are shown on the product pages and at checkout.',
    'coupon': 'Current offers, if any, are shown on the product pages and at checkout.',
    'payment': 'You can pay online at checkout through our secure payment gateway. The options available to you are shown at checkout.',
    'upi': 'You can pay online at checkout through our secure payment gateway. The options available to you are shown at checkout.',
    'credit card': 'You can pay online at checkout through our secure payment gateway. The options available to you are shown at checkout.',
    'debit card': 'You can pay online at checkout through our secure payment gateway. The options available to you are shown at checkout.',
    'cod': 'The payment options available to you are shown at checkout.',
    'cash on delivery': 'The payment options available to you are shown at checkout.',
    'delivery': 'Delivery charges and the expected delivery time depend on your address and are shown at checkout.',
    'shipping': 'Delivery charges and the expected delivery time depend on your address and are shown at checkout.',
    'delivery time': 'The expected delivery time depends on your address and is shown at checkout.',
    'track': 'Log in and open your orders in My Account to see the latest status of your order.',
    'track order': 'Log in and open your orders in My Account to see the latest status of your order.',
    'order status': 'Log in and open your orders in My Account to see the latest status of your order.',
    'cancel': _FAQ_TEAM, 'return': _FAQ_TEAM, 'refund': _FAQ_TEAM, 'exchange': _FAQ_TEAM,
    'replacement': _FAQ_TEAM, 'return policy': _FAQ_TEAM, 'exchange policy': _FAQ_TEAM,
    'damaged': _FAQ_TEAM, 'wrong item': _FAQ_TEAM,
    'quality': _FAQ_QUALITY, 'fresh': _FAQ_QUALITY, 'freshness': _FAQ_QUALITY, 'expiry': _FAQ_QUALITY,
    'shelf life': _FAQ_QUALITY, 'storage': _FAQ_QUALITY, 'ingredients': _FAQ_QUALITY,
    'allergy': _FAQ_QUALITY, 'allergen': _FAQ_QUALITY, 'organic': _FAQ_QUALITY,
    'contact': _store_contact_line, 'support': _store_contact_line, 'help': _store_contact_line,
    'customer care': _store_contact_line, 'phone number': _store_contact_line, 'email': _store_contact_line,
    'address': _store_contact_line, 'location': _store_contact_line, 'timing': _store_contact_line,
    'hours': _store_contact_line, 'open': _store_contact_line, 'human': _store_contact_line,
    'talk to agent': _store_contact_line, 'real person': _store_contact_line,
    'thank': 'You are welcome! Is there anything else I can help you with?',
    'thanks': 'You are welcome! Is there anything else I can help you with?',
    'bye': 'Goodbye! Thank you for visiting OWNEATMART.',
    'ok': 'Great! Let me know if you need anything else.',
    'okay': 'Great! Let me know if you need anything else.',
}

CHATBOT_FALLBACK = ("Sorry, I couldn't understand your question. You can ask me about:\n"
                    "\u2022 Products & Categories\n\u2022 Orders & Delivery\n\u2022 Payment Options\n"
                    "\u2022 Contact Support\n\nOr send us a message from the Contact page.")

def _chatbot_llm():
    """Build a ChatGroq instance, or return None when no API key is configured."""
    from langchain_groq import ChatGroq

    api_key = settings.GROQ_API_KEY.strip()
    if not api_key:
        return None
    model = settings.GROQ_MODEL.strip().lower()
    return ChatGroq(model=model, api_key=api_key, temperature=0.3)


def _chatbot_product_context(message):
    """Search the product database and build context lines for the LLM."""
    from .models import Product
    words = re.findall(r'[a-z]{3,}', message.lower())
    stop_words = {'what', 'which', 'about', 'tell', 'please', 'want', 'show',
                  'your', 'some', 'list', 'all', 'for', 'and', 'with', 'any',
                  'the', 'how', 'much', 'price', 'some'}
    keywords = [w for w in words if w not in stop_words]
    products = []
    if keywords:
        q = Q()
        for w in keywords:
            q |= Q(name__icontains=w) | Q(brand__icontains=w) \
               | Q(brand_ref__name__icontains=w) | Q(article__icontains=w) \
               | Q(description__icontains=w)
        products = list(Product.objects.filter(q, is_active=True)
                        .select_related('brand_ref').distinct()[:5])
    if not products:
        products = list(Product.objects.filter(is_active=True, featured=True)
                        .select_related('brand_ref')[:3])
    lines = []
    for p in products:
        brand = p.brand_ref.name if p.brand_ref else (p.brand or 'N/A')
        lines.append(f"- {p.name} | Brand: {brand} | Price: Rs.{p.price} | MRP: Rs.{p.mrp}")
    return "\n".join(lines) if lines else "(No products found in the database for this question.)"


def _chatbot_llm_reply(user_message, request):
    try:
        from langchain_core.prompts import PromptTemplate
        from langchain_core.output_parsers import StrOutputParser
        llm = _chatbot_llm()
        if llm is None:
            return CHATBOT_FALLBACK
        product_context = _chatbot_product_context(user_message)
        prompt = PromptTemplate.from_template(
            template=(
                "You are the customer support assistant of OWNEATMART, an online dry fruits and nuts store. "
                "Answer the customer's question in 3-4 short lines in simple English.\n\n"
                "Store details (use only what is filled in):\n{store_details}\n\n"
                "Products from our database:\n{product_context}\n"
                "Question: {topic}\n\n"
                "Use only the information above. Never invent products, prices, offers, delivery charges, "
                "delivery times, or return, refund or cancellation policies. If the answer is not above, "
                "say you are not sure and ask the customer to use the Contact page."
            ),
        )
        chain = prompt | llm | StrOutputParser()
        return chain.invoke(input={
            'topic': user_message,
            'product_context': product_context,
            'store_details': _chatbot_store_details(),
        })
    except Exception as e:
        logger.error('Chatbot LLM error: %s', str(e))
        return CHATBOT_FALLBACK


def chatbot_reply(user_message, request=None):
    user = re.sub(r'\s+', ' ', user_message.strip().lower())
    if not user:
        return CHATBOT_FALLBACK

    is_admin_user = bool(request) and request.user.is_authenticated and is_admin(request.user)
    if is_admin_user:
        from .services.admin_reporting import generate_admin_sql_report

        llm = _chatbot_llm()
        if llm is None:
            return 'Admin database reports are unavailable because GROQ_API_KEY is not configured.'
        try:
            return generate_admin_sql_report(user_message, llm)
        except Exception:
            logger.exception('Admin chatbot report failed')
            return 'I could not generate this database report. Please refine the question and try again.'

    # Match most specific keys first (more words, then longer phrase)
    keys = sorted(CHATBOT_FAQ, key=lambda k: (len(k.split()), len(k)), reverse=True)
    for key in keys:
        if re.search(r'(?<!\w)' + re.escape(key) + r'(?!\w)', user):
            return _faq_value(CHATBOT_FAQ[key])

    # Loose match for compact variants (e.g. "smart watch" -> "smartwatch")
    user_compact = user.replace(' ', '')
    for key in keys:
        if ' ' not in key and len(key) >= 4 and key in user_compact:
            return _faq_value(CHATBOT_FAQ[key])

    # No FAQ match -> Groq LLM with live database context
    return _chatbot_llm_reply(user_message, request)


@csrf_exempt
def chatbot_api(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
        message = data.get('message', '').strip()
        if not message:
            return JsonResponse({'reply': 'Please type a question and I will do my best to help!'})
        reply = chatbot_reply(message, request)
        return JsonResponse({'reply': reply})
    except Exception as e:
        logger.error('Chatbot error: %s', str(e))
        return JsonResponse({'reply': CHATBOT_FALLBACK})

def shiprocket(request):
    order = OrderItem.objects.all()
    print(order)
    return render(request, 'Test.html')

    