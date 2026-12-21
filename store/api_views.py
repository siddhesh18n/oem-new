"""REST-style AJAX API views for product variant selection."""

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.db.models import Prefetch
from .models import Product, ProductImage, ProductVariant, Color, Size
from .views import (
    get_product_images_for_color, get_variant_effective_stock,
    get_variants_store_stock_batch,
)


def api_product_colors(request, product_id):
    """GET /api/product/<id>/colors/
    Returns all available colors for a product with stock counts."""
    product = get_object_or_404(
        Product.objects.prefetch_related(
            Prefetch(
                'variant_images',
                queryset=ProductImage.objects.select_related('color', 'variant__color'),
            ),
            Prefetch(
                'variants',
                queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
            ),
        ),
        id=product_id,
        is_active=True,
    )
    variants = list(product.variants.all())
    color_ids = {variant.color_id for variant in variants if variant.color_id}
    colors = Color.objects.filter(id__in=color_ids).order_by('sort_order')
    color_details = []
    for c in colors:
        color_variants = [variant for variant in variants if variant.color_id == c.id]
        v_store_stock = get_variants_store_stock_batch(color_variants)
        total_stock = sum(v_store_stock.get(v.id, v.stock) for v in color_variants)
        images = get_product_images_for_color(
            product, color_id=c.id, color_name=c.name,
        )
        color_details.append({
            'id': c.id,
            'name': c.name,
            'hex': c.hex_code,
            'total_stock': total_stock,
            'available': total_stock > 0,
            'image': images[0] if images else '',
            'images': images,
        })
    return JsonResponse({'colors': color_details})


def api_product_sizes(request, product_id):
    """GET /api/product/<id>/sizes/?color_id=X
    Returns all available sizes, optionally filtered by color."""
    product = get_object_or_404(Product, id=product_id, is_active=True)
    color_id = request.GET.get('color_id')
    qs = product.variants.filter(is_active=True).select_related('color', 'size')
    if color_id:
        qs = qs.filter(color_id=color_id)
    sizes = Size.objects.filter(variants__in=qs).distinct().order_by('sort_order')
    variants = list(qs)
    v_store_stock = get_variants_store_stock_batch(variants)
    size_details = []
    for s in sizes:
        sv = [v for v in variants if v.size_id == s.id]
        stock_count = sum(v_store_stock.get(v.id, v.stock) for v in sv)
        size_details.append({
            'id': s.id,
            'name': s.name,
            'stock': stock_count,
            'available': stock_count > 0,
        })
    return JsonResponse({'sizes': size_details})


def api_product_variant(request, product_id):
    """GET /api/product/<id>/variant/?color_id=X&size_id=Y
    Returns the matching variant with price, stock, images."""
    product = get_object_or_404(
        Product.objects.prefetch_related(
            Prefetch(
                'variant_images',
                queryset=ProductImage.objects.select_related('color', 'variant__color'),
            ),
            Prefetch(
                'variants',
                queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size'),
            ),
        ),
        id=product_id,
        is_active=True,
    )
    color_id = request.GET.get('color_id')
    size_id = request.GET.get('size_id')
    if not color_id or not size_id:
        return JsonResponse({'error': 'color_id and size_id are required'}, status=400)
    qs = ProductVariant.objects.filter(
        product=product, color_id=color_id, size_id=size_id, is_active=True,
    ).select_related('color', 'size')
    variant = qs.first()
    if not variant:
        return JsonResponse({'found': False, 'product_id': product.id})
    images = get_product_images_for_color(
        product, color_id=variant.color_id,
        color_name=variant.color.name if variant.color else '',
    )
    effective_stock = get_variant_effective_stock(variant)
    avail_sizes = []
    for sv in ProductVariant.objects.filter(product=product, color_id=color_id, is_active=True).select_related('size'):
        s_stock = get_variant_effective_stock(sv)
        avail_sizes.append({
            'id': sv.size_id,
            'name': sv.size.name if sv.size else '',
            'stock': s_stock,
            'available': s_stock > 0,
        })
    return JsonResponse({
        'found': True,
        'id': variant.id,
        'product_id': product.id,
        'sku': variant.sku,
        'price': str(variant.price),
        'mrp': str(variant.mrp),
        'stock': effective_stock,
        'barcode': variant.barcode or '',
        'image': images[0] if images else '',
        'images': images,
        'color': variant.color.name if variant.color else '',
        'color_id': variant.color_id,
        'color_hex': variant.color.hex_code if variant.color else '',
        'size': variant.size.name if variant.size else '',
        'size_id': variant.size_id,
        'discount': variant.discount_percent,
        'available_sizes': avail_sizes,
    })
