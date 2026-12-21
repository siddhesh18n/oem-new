import os
import json
import csv
import io
import random
import string
import re
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from decimal import Decimal
from django.db import transaction
from django.db.models import (
    Count, Exists, F, IntegerField, Max, OuterRef, Prefetch, Q, Subquery, Sum,
    Value,
)
from django.db.models.functions import Coalesce
from django.db.models.functions import TruncMonth
from django.http import JsonResponse, HttpResponse
from django.conf import settings
from django.utils import timezone
from django.views.decorators.http import require_POST
from urllib.parse import urlencode
from datetime import timedelta
from .models import *
from .forms import ProductImportForm
from .import_utils import import_products_from_file
from .services.shiprocket import process_shipment, sync_tracking_status, _login
from .allocation import (
    get_low_stock_alerts, get_orders_per_store, allocate_order_to_store,
    find_best_store_for_order, get_store_availability, get_store_fulfillment,
)


def is_admin(user):
    return user.is_staff


def _admin_context(active_section, active_sub=None):
    return {
        'active_section': active_section,
        'active_sub': active_sub,
    }


# ── DASHBOARD ──────────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def dashboard(request):
    total_products = Product.objects.count()
    total_variants = ProductVariant.objects.count()
    total_categories = MainCategory.objects.filter(is_active=True).count()
    total_brands = Brand.objects.filter(is_active=True).count()
    total_orders = Order.objects.count()
    pending_orders = Order.objects.filter(status='pending').count()
    total_customers = User.objects.filter(is_staff=False).count()
    total_revenue = Order.objects.filter(payment_status='completed').aggregate(
        total=Sum('total_amount')
    )['total'] or 0
    low_stock = ProductVariant.objects.filter(stock__gt=0, stock__lte=5, is_active=True).count()
    out_of_stock = ProductVariant.objects.filter(stock=0, is_active=True).count()

    recent_orders = Order.objects.select_related('user').order_by('-created_at')[:10]
    low_stock_variants = ProductVariant.objects.filter(
        stock__gt=0, stock__lte=5, is_active=True
    ).select_related('product', 'color', 'size')[:10]
    top_products = Product.objects.filter(is_active=True).annotate(
        variant_count=Count('variants')
    ).order_by('-variant_count')[:5]

    ctx = _admin_context('dashboard')
    ctx.update({
        'total_products': total_products,
        'total_variants': total_variants,
        'total_categories': total_categories,
        'total_brands': total_brands,
        'total_orders': total_orders,
        'pending_orders': pending_orders,
        'total_customers': total_customers,
        'total_revenue': total_revenue,
        'low_stock': low_stock,
        'out_of_stock': out_of_stock,
        'recent_orders': recent_orders,
        'low_stock_variants': low_stock_variants,
        'top_products': top_products,
    })
    return render(request, 'store/admin_dashboard/dashboard.html', ctx)


# ── CATALOG: PRODUCTS ──────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def product_list(request):
    q = request.GET.get('q', '')
    status_filter = request.GET.get('status', '')
    brand_filter = request.GET.get('brand', '')
    category_filter = request.GET.get('category', '')

    products = Product.objects.all().select_related(
        'brand_ref', 'sub_category__main_category'
    ).prefetch_related(
        Prefetch('variant_images', queryset=ProductImage.objects.filter(is_primary=True)),
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True)),
    ).order_by('-created_at')

    if q:
        products = products.filter(
            Q(name__icontains=q) | Q(sku__icontains=q) | Q(brand_ref__name__icontains=q)
        )
    if status_filter:
        products = products.filter(status=status_filter)
    if brand_filter:
        products = products.filter(brand_ref_id=brand_filter)
    if category_filter:
        products = products.filter(sub_category_id=category_filter)

    products = list(products)
    variants = [
        variant
        for product in products
        for variant in product.variants.all()
    ]
    variant_ids = [variant.pk for variant in variants]
    stock_by_variant = {}
    inventory_variant_ids = set()
    if variant_ids:
        for row in StoreInventory.objects.filter(
            variant_id__in=variant_ids,
            store__is_active=True,
        ).values('variant_id').annotate(total=Sum('quantity')):
            inventory_variant_ids.add(row['variant_id'])
            stock_by_variant[row['variant_id']] = row['total'] or 0

        for row in BranchStock.objects.filter(
            variant_id__in=variant_ids,
            branch__store__is_active=True,
        ).values('variant_id').annotate(total=Sum('stock')):
            inventory_variant_ids.add(row['variant_id'])
            stock_by_variant[row['variant_id']] = (
                stock_by_variant.get(row['variant_id'], 0) + (row['total'] or 0)
            )

    product_data = []
    for p in products:
        primary_img = p.variant_images.first()
        product_variants = list(p.variants.all())
        total_stock = sum(
            stock_by_variant.get(variant.pk, 0)
            if variant.pk in inventory_variant_ids else variant.stock
            for variant in product_variants
        ) if product_variants else p.stock
        product_data.append({
            'id': p.id,
            'name': p.name,
            'sku': p.sku or '-',
            'brand': p.brand_ref.name if p.brand_ref else '-',
            'category': p.sub_category.name if p.sub_category else '-',
            'weights': ', '.join(sorted({v.size.name for v in product_variants if v.size}, key=lambda x: (len(x), x))) or '—',
            'status': p.status,
            'is_active': p.is_active,
            'total_stock': total_stock,
            'price': str(p.min_variant_price),
            'image': primary_img.image.url if primary_img and primary_img.image else (primary_img.image_url if primary_img and primary_img.image_url else ''),
        })

    brands = Brand.objects.filter(is_active=True).order_by('name')
    categories = SubCategory.objects.filter(is_active=True).order_by('name')

    ctx = _admin_context('catalog', 'products')
    ctx.update({
        'products': product_data,
        'brands': brands,
        'categories': categories,
        'q': q, 'status_filter': status_filter, 'brand_filter': brand_filter,
        'category_filter': category_filter,
    })
    return render(request, 'store/admin_dashboard/products.html', ctx)


@login_required
@user_passes_test(is_admin)
def product_form(request, product_id=None):
    product = None
    if product_id:
        product = get_object_or_404(Product.objects.prefetch_related(
            'variants__color', 'variants__size', 'variant_images'
        ), id=product_id)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, 'Product name is required.')
            return redirect('adm_product_form' if not product_id else 'adm_product_edit', product_id=product_id)

        brand_ref_id = request.POST.get('brand_ref')
        sub_category_id = request.POST.get('sub_category')
        description = request.POST.get('description', '').strip()
        short_description = request.POST.get('short_description', '').strip()
        status = request.POST.get('status', 'active')
        price = request.POST.get('price', 0)
        mrp = request.POST.get('mrp', 0)
        weight_ids = request.POST.getlist('weights')

        data = {
            'name': name,
            'description': description,
            'short_description': short_description,
            'status': status,
            'price': price,
            'mrp': mrp,
            'brand_ref_id': brand_ref_id or None,
            'sub_category_id': sub_category_id or None,
        }

        if product:
            for attr, val in data.items():
                setattr(product, attr, val)
            product.save()
            messages.success(request, f'Product "{name}" updated.')
        else:
            sku = request.POST.get('sku', '').strip() or None
            product = Product.objects.create(sku=sku, **data)
            messages.success(request, f'Product "{name}" created.')

        # Handle images
        images = request.FILES.getlist('images')
        for i, img in enumerate(images):
            ProductImage.objects.create(
                product=product,
                image=img,
                is_primary=(i == 0 and not product.variant_images.filter(is_primary=True).exists()),
                sort_order=i,
            )

        # Weight-based variants: each pack size has its own price, MRP and stock.
        # Existing legacy colour variants are deliberately retained for compatibility.
        existing_weight_variants = {
            v.size_id: v for v in product.variants.filter(color__isnull=True, size__isnull=False)
        }
        for raw_size_id in weight_ids:
            try:
                size_id = int(raw_size_id)
            except (TypeError, ValueError):
                continue
            size_obj = Size.objects.filter(pk=size_id).first()
            if not size_obj:
                continue
            try:
                variant_price = Decimal(request.POST.get(f'weight_price_{size_id}', str(price or '0')))
                variant_mrp = Decimal(request.POST.get(f'weight_mrp_{size_id}', str(mrp or '0')))
                variant_stock = max(0, int(request.POST.get(f'weight_stock_{size_id}', '0') or 0))
            except Exception:
                messages.error(request, f'Invalid price or stock for {size_obj.name}.')
                return redirect('adm_product_edit', product_id=product.id)
            variant = existing_weight_variants.get(size_id)
            if variant:
                variant.price = variant_price
                variant.mrp = variant_mrp
                variant.stock = variant_stock
                variant.is_active = True
                variant.save()
            else:
                base_sku = product.sku or f'OWM-{product.id}'
                normalized_weight = size_obj.name.lower().replace(' ', '').replace('/', '-')
                ProductVariant.objects.create(
                    product=product, size=size_obj, color=None,
                    sku=f'{base_sku}-{normalized_weight}',
                    price=variant_price, mrp=variant_mrp, stock=variant_stock,
                )

        return redirect('adm_product_list')

    brands = Brand.objects.filter(is_active=True).order_by('name')
    main_categories = MainCategory.objects.filter(is_active=True).order_by('sort_order', 'name')
    sub_categories = SubCategory.objects.filter(is_active=True).order_by('name')
    # Offer standard dry-fruit pack weights without deleting or renaming legacy sizes.
    weight_labels = ['100g', '250g', '500g', '1kg', '2kg']
    weight_sizes = []
    for order, label in enumerate(weight_labels, start=1):
        size_obj, _ = Size.objects.get_or_create(name=label, defaults={'sort_order': order})
        weight_sizes.append(size_obj)
    weight_variant_map = {
        v.size_id: v for v in product.variants.filter(color__isnull=True, size__isnull=False)
    } if product else {}
    selected_weights = list(weight_variant_map.keys())
    for weight in weight_sizes:
        weight.variant = weight_variant_map.get(weight.id)

    ctx = _admin_context('catalog', 'products')
    ctx.update({
        'product': product,
        'brands': brands,
        'main_categories': main_categories,
        'sub_categories': sub_categories,
        'weight_sizes': weight_sizes,
        'selected_weights': selected_weights,
    })
    return render(request, 'store/admin_dashboard/product_form.html', ctx)


@login_required
@user_passes_test(is_admin)
def product_action(request, product_id, action):
    product = get_object_or_404(Product, id=product_id)
    if action == 'delete':
        name = product.name
        product.delete()
        messages.success(request, f'"{name}" deleted permanently.')
        return redirect('adm_product_list')
    if action == 'delist':
        product.status = 'delisted'
        product.is_active = False
        product.save()
        messages.success(request, f'"{product.name}" delisted.')
    elif action == 'activate':
        product.status = 'active'
        product.is_active = True
        product.save()
        messages.success(request, f'"{product.name}" activated.')
    elif action == 'inactivate':
        product.status = 'inactive'
        product.is_active = False
        product.save()
        messages.success(request, f'"{product.name}" deactivated.')
    return redirect('adm_product_list')


@login_required
@user_passes_test(is_admin)
def product_bulk_delete(request):
    if request.method == 'POST':
        ids = request.POST.getlist('product_ids')
        count = Product.objects.filter(id__in=ids).count()
        Product.objects.filter(id__in=ids).delete()
        messages.success(request, f'{count} products deleted permanently.')
    return redirect('adm_product_list')


# ── CATALOG: CATEGORIES ────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def category_list(request):
    main_cats = MainCategory.objects.filter(is_active=True).prefetch_related(
        Prefetch('subcategories', queryset=SubCategory.objects.filter(is_active=True))
    ).order_by('sort_order', 'name')
    ctx = _admin_context('catalog', 'categories')
    ctx.update({'main_categories': main_cats})
    return render(request, 'store/admin_dashboard/categories.html', ctx)


@login_required
@user_passes_test(is_admin)
def category_create(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        parent_id = request.POST.get('parent_id')
        if name:
            image = request.FILES.get('image')
            if parent_id:
                parent = get_object_or_404(MainCategory, id=parent_id)
                SubCategory.objects.create(name=name, main_category=parent, image=image)
            else:
                MainCategory.objects.create(name=name, image=image)
            messages.success(request, f'Category "{name}" created.')
        return redirect('adm_category_list')
    return redirect('adm_category_list')


@login_required
@user_passes_test(is_admin)
def category_edit(request, cat_id, cat_type):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if cat_type == 'main':
            cat = get_object_or_404(MainCategory, id=cat_id)
            cat.name = name
            if request.FILES.get('image'):
                cat.image = request.FILES['image']
            cat.save()
        else:
            cat = get_object_or_404(SubCategory, id=cat_id)
            cat.name = name
            if request.FILES.get('image'):
                cat.image = request.FILES['image']
            parent_id = request.POST.get('parent_id')
            if parent_id:
                cat.main_category_id = parent_id
            cat.save()
        messages.success(request, 'Category updated.')
        return redirect('adm_category_list')
    return redirect('adm_category_list')


# ── CATALOG: BRANDS ────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def brand_list(request):
    brands = Brand.objects.all().annotate(
        product_count=Count('products')
    ).order_by('name')
    ctx = _admin_context('catalog', 'brands')
    ctx.update({'brands': brands})
    return render(request, 'store/admin_dashboard/brands.html', ctx)


@login_required
@user_passes_test(is_admin)
def brand_create(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if name:
            Brand.objects.create(name=name)
            messages.success(request, f'Brand "{name}" created.')
        return redirect('adm_brand_list')
    return redirect('adm_brand_list')


# ── CATALOG: VARIANTS ──────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def variant_list(request):
    q = request.GET.get('q', '')
    variants = ProductVariant.objects.select_related(
        'product', 'color', 'size'
    ).order_by('-created_at')
    if q:
        variants = variants.filter(
            Q(sku__icontains=q) | Q(barcode__icontains=q) | Q(product__name__icontains=q)
        )
    ctx = _admin_context('catalog', 'variants')
    ctx.update({'variants': variants, 'q': q})
    return render(request, 'store/admin_dashboard/variants.html', ctx)


# ── CATALOG: COLORS ────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def color_list(request):
    colors = Color.objects.all().annotate(
        variant_count=Count('variants')
    ).order_by('sort_order', 'name')
    ctx = _admin_context('catalog', 'colors')
    ctx.update({'colors': colors})
    return render(request, 'store/admin_dashboard/colors.html', ctx)


@login_required
@user_passes_test(is_admin)
def color_create(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        hex_code = request.POST.get('hex_code', '#000000')
        sort_order = request.POST.get('sort_order', 0)
        if name:
            Color.objects.create(name=name, hex_code=hex_code, sort_order=sort_order)
            messages.success(request, f'Color "{name}" created.')
        return redirect('adm_color_list')
    return redirect('adm_color_list')


# ── CATALOG: SIZES ─────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def size_list(request):
    sizes = [s for s in Size.objects.all().annotate(
        variant_count=Count('variants')
    ).order_by('sort_order') if re.match(r'^\s*\d+(?:\.\d+)?\s*(?:g|gm|gram|grams|kg|kilogram|kilograms)$', s.name, re.I)]
    ctx = _admin_context('catalog', 'sizes')
    ctx.update({'sizes': sizes})
    return render(request, 'store/admin_dashboard/sizes.html', ctx)


@login_required
@user_passes_test(is_admin)
def size_create(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        sort_order = request.POST.get('sort_order', 0)
        if name and re.match(r'^\s*\d+(?:\.\d+)?\s*(?:g|gm|gram|grams|kg|kilogram|kilograms)$', name, re.I):
            Size.objects.get_or_create(name=name, defaults={'sort_order': sort_order})
            messages.success(request, f'Pack weight "{name}" is available.')
        elif name:
            messages.error(request, 'Enter a weight such as 100g, 500g or 1kg.')
        return redirect('adm_size_list')
    return redirect('adm_size_list')


# ── INVENTORY ──────────────────────────────────────────────────────────────

def _attach_store_inventory_totals(variants, stores):
    variants = list(variants)
    variant_ids = [variant.pk for variant in variants]
    store_ids = [store.pk for store in stores]
    totals = {}
    if variant_ids and store_ids:
        for row in StoreInventory.objects.filter(
            variant_id__in=variant_ids,
            store_id__in=store_ids,
        ).values('variant_id', 'store_id').annotate(total=Sum('quantity')):
            totals[(row['variant_id'], row['store_id'])] = row['total']
        for row in BranchStock.objects.filter(
            variant_id__in=variant_ids,
            branch__store_id__in=store_ids,
        ).values('variant_id', 'branch__store_id').annotate(total=Sum('stock')):
            key = (row['variant_id'], row['branch__store_id'])
            totals[key] = totals.get(key, 0) + row['total']

    for variant in variants:
        variant.store_stock_values = [
            totals.get((variant.pk, store.pk), 0) for store in stores
        ]
        variant.total_store_stock = sum(variant.store_stock_values)
    return variants


@login_required
@user_passes_test(is_admin)
def inventory(request):
    q = request.GET.get('q', '')
    store_filter = request.GET.get('store', '')
    variants = ProductVariant.objects.select_related(
        'product', 'color', 'size'
    ).order_by('-created_at')

    if q:
        variants = variants.filter(
            Q(sku__icontains=q) | Q(barcode__icontains=q) | Q(product__name__icontains=q)
        )
    if store_filter:
        variants = variants.filter(Exists(
            StoreInventory.objects.filter(
                variant_id=OuterRef('pk'),
                store_id=store_filter,
            )
        ) | Exists(
            BranchStock.objects.filter(
                variant_id=OuterRef('pk'),
                branch__store_id=store_filter,
            )
        ))

    stores = list(Store.objects.filter(is_active=True).order_by('store_id'))
    variants = _attach_store_inventory_totals(variants, stores)
    ctx = _admin_context('inventory', 'overview')
    ctx.update({
        'variants': variants,
        'stores': stores,
        'q': q,
        'store_filter': store_filter,
    })
    return render(request, 'store/admin_dashboard/inventory.html', ctx)


@login_required
@user_passes_test(is_admin)
def download_inventory_excel(request):
    q = request.GET.get('q', '')
    store_filter = request.GET.get('store', '')
    variants = ProductVariant.objects.select_related(
        'product', 'color', 'size'
    ).order_by('-created_at')

    if q:
        variants = variants.filter(
            Q(sku__icontains=q) | Q(barcode__icontains=q) | Q(product__name__icontains=q)
        )
    if store_filter:
        variants = variants.filter(Exists(
            StoreInventory.objects.filter(
                variant_id=OuterRef('pk'),
                store_id=store_filter,
            )
        ) | Exists(
            BranchStock.objects.filter(
                variant_id=OuterRef('pk'),
                branch__store_id=store_filter,
            )
        ))

    stores = list(Store.objects.filter(is_active=True).order_by('store_id'))
    variants = _attach_store_inventory_totals(variants, stores)

    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from datetime import date

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Inventory'

    header_font = Font(bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='1E3A5F', end_color='1E3A5F', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='B4C6E7'),
        right=Side(style='thin', color='B4C6E7'),
        top=Side(style='thin', color='B4C6E7'),
        bottom=Side(style='thin', color='B4C6E7'),
    )
    center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)

    ws.cell(row=1, column=1, value=f'Inventory Report - {date.today()}').font = Font(bold=True, size=14, color='1E3A5F')
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=5 + len(stores))

    headers = ['Barcode', 'SKU', 'Product', 'Color', 'Size', 'Price'] + [s.store_id for s in stores] + ['Total']
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=3, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border

    for row_idx, v in enumerate(variants, start=4):
        row_data = [
            v.barcode or '',
            v.sku,
            v.product.name,
            v.color.name if v.color else '',
            v.size.name if v.size else '',
            v.price or 0,
        ]
        row_data.extend(v.store_stock_values)
        row_data.append(v.total_store_stock)

        for col_idx, value in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = Font(size=10)
            cell.alignment = Alignment(horizontal='center' if col_idx > 1 else 'left', vertical='center')
            cell.border = thin_border

    for i, w in enumerate([18, 16, 30, 14, 10, 10], start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    for i in range(7, 7 + len(stores)):
        ws.column_dimensions[chr(64 + i)].width = 12

    ws.freeze_panes = 'A4'

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="inventory_{date.today().isoformat()}.xlsx"'
    return response


@login_required
@user_passes_test(is_admin)
def stock_update(request):
    if request.method == 'POST':
        variant_id = request.POST.get('variant_id')
        store_id = request.POST.get('store_id')
        stock_qty = request.POST.get('stock', 0)
        if variant_id and store_id:
            try:
                quantity = int(stock_qty)
                if quantity < 0:
                    raise ValueError
                variant = get_object_or_404(ProductVariant, id=variant_id)
                store = get_object_or_404(Store, id=store_id)
                from .inventory import adjust_stock
                adjust_stock(
                    store,
                    variant.product,
                    quantity,
                    variant,
                    reason='physical_count',
                    note='Updated from the admin stock overview.',
                    user=request.user,
                )
                messages.success(request, 'Stock updated.')
            except ValueError:
                messages.error(request, 'Stock quantity must be a non-negative whole number.')
        return redirect('adm_inventory')
    return redirect('adm_inventory')


# ── BARCODE SEARCH ─────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def barcode_search(request):
    result = None
    barcode = ''
    if request.method == 'POST':
        barcode = request.POST.get('barcode', '').strip()
        variant = ProductVariant.objects.filter(barcode=barcode).select_related(
            'product', 'color', 'size'
        ).prefetch_related(
            Prefetch('store_inventory', queryset=StoreInventory.objects.select_related('store'))
        ).first()
        if variant:
            store_data = []
            total = 0
            for si in variant.store_inventory.all():
                store_data.append({'store': si.store.store_id, 'quantity': si.quantity})
                total += si.quantity
            result = {
                'found': True,
                'variant': variant,
                'store_data': store_data,
                'total_stock': total,
            }
        else:
            result = {'found': False}
    ctx = _admin_context('inventory', 'barcode')
    ctx.update({'result': result, 'barcode': barcode})
    return render(request, 'store/admin_dashboard/barcode_search.html', ctx)


# ── IMPORT PRODUCTS ────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def import_products(request):
    import_result = None
    if request.method == 'POST' and request.FILES.get('import_file'):
        file = request.FILES['import_file']
        ext = os.path.splitext(file.name)[1].lower() if '.' in file.name else ''
        download_images = request.POST.get('download_images') == '1'
        if ext not in ('.csv', '.xlsx'):
            messages.error(request, 'Only .csv and .xlsx files are supported.')
        else:
            result = import_products_from_file(file, ext, update_existing=True, download_images=download_images)
            import_result = result
            ImportLog.objects.create(
                user=request.user,
                file_name=file.name,
                imported_count=result.get('created', 0) + result.get('updated', 0),
                failed_count=len(result.get('errors', [])),
                error_report='\n'.join(result.get('errors', [])[:100]),
            )
            if result.get('created') or result.get('updated'):
                messages.success(request,
                    f"Imported: {result.get('created',0)} created, {result.get('updated',0)} updated, "
                    f"{result.get('variants_created',0)} variants, {result.get('images_downloaded',0)} images.")
            for err in (result.get('errors', [])[:10]):
                messages.warning(request, err)
            return redirect('adm_import_products')

    recent_logs = ImportLog.objects.select_related('user').all()[:10]
    ctx = _admin_context('import_export', 'import')
    ctx.update({'import_result': import_result, 'recent_logs': recent_logs})
    return render(request, 'store/admin_dashboard/import_products.html', ctx)


@login_required
@user_passes_test(is_admin)
def download_error_report(request, log_id):
    log = get_object_or_404(ImportLog, id=log_id)
    response = HttpResponse(log.error_report, content_type='text/plain')
    response['Content-Disposition'] = f'attachment; filename="import_errors_{log.id}.txt"'
    return response


@login_required
@user_passes_test(is_admin)
def download_sample(request):
    from .sample_excel import generate_sample_excel
    buffer = generate_sample_excel()
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="product_sample.xlsx"'
    return response


@login_required
@user_passes_test(is_admin)
def import_logs(request):
    logs = ImportLog.objects.select_related('user').all()[:100]
    ctx = _admin_context('import_export', 'logs')
    ctx.update({'logs': logs})
    return render(request, 'store/admin_dashboard/import_logs.html', ctx)


# ── IMPORT BRANCH STOCK ────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def import_branch_stock(request):
    result = None
    if request.method == 'POST' and request.FILES.get('import_file'):
        file = request.FILES['import_file']
        ext = os.path.splitext(file.name)[1].lower() if '.' in file.name else ''
        if ext not in ('.csv', '.xlsx'):
            messages.error(request, 'Only .csv and .xlsx files are supported.')
            return redirect('adm_import_branch_stock')

        updated = 0
        not_found = 0
        errors = []

        try:
            rows = []
            if ext == '.csv':
                content = file.read().decode('utf-8-sig')
                reader = csv.DictReader(io.StringIO(content))
                for row in reader:
                    rows.append(row)
            else:
                import openpyxl
                wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
                ws = wb.active
                rows_iter = ws.iter_rows(values_only=True)
                headers = [str(cell).strip().lower() if cell else '' for cell in next(rows_iter, [])]
                for row_values in rows_iter:
                    row = {}
                    for i, val in enumerate(row_values):
                        if i < len(headers):
                            row[headers[i]] = str(val).strip() if val is not None else ''
                    if any(row.values()):
                        rows.append(row)
                wb.close()

            for row_num, row in enumerate(rows, start=2):
                barcode = row.get('barcode', row.get('barcode ', '')).strip()
                mrp_val = row.get('mrp', row.get('mrp ', '')).strip()
                discount_val = row.get('discount', row.get('discount ', '')).strip()
                stock_val = row.get('stock', row.get('stock ', '')).strip()
                store_id_val = row.get('store id', row.get('store_id', row.get('storeid', ''))).strip()

                if not barcode and not mrp_val and not discount_val and not stock_val and not store_id_val:
                    continue
                if not barcode:
                    errors.append(f"Row {row_num}: Missing barcode")
                    continue

                try:
                    variant = ProductVariant.objects.get(barcode=barcode)
                except ProductVariant.DoesNotExist:
                    errors.append(f"Row {row_num}: No variant found with barcode '{barcode}'")
                    not_found += 1
                    continue

                update_data = {}

                if mrp_val:
                    try:
                        new_mrp = Decimal(mrp_val)
                        update_data['mrp'] = new_mrp
                    except Exception:
                        errors.append(f"Row {row_num}: Invalid MRP value '{mrp_val}'")
                        continue

                if discount_val:
                    try:
                        new_discount = Decimal(discount_val)
                        if new_discount < 0:
                            errors.append(f"Row {row_num}: Discount cannot be negative")
                            continue
                        update_data['price'] = update_data.get('mrp', variant.mrp) - new_discount
                        if update_data['price'] < 0:
                            errors.append(f"Row {row_num}: Discount exceeds MRP, price would be negative")
                            continue
                    except Exception:
                        errors.append(f"Row {row_num}: Invalid discount value '{discount_val}'")
                        continue

                if stock_val:
                    try:
                        new_stock = int(stock_val)
                        if new_stock < 0:
                            errors.append(f"Row {row_num}: Stock cannot be negative")
                            continue
                        update_data['stock'] = new_stock
                    except Exception:
                        errors.append(f"Row {row_num}: Invalid stock value '{stock_val}'")
                        continue

                if update_data:
                    ProductVariant.objects.filter(id=variant.id).update(**update_data)
                    updated += 1

                if store_id_val:
                    store = Store.objects.filter(store_id=store_id_val).first()
                    if not store:
                        errors.append(f"Row {row_num}: No store found with ID '{store_id_val}'")
                        not_found += 1
                    else:
                        qty = int(stock_val) if stock_val else 0
                        StoreInventory.objects.update_or_create(
                            store=store,
                            variant=variant,
                            defaults={
                                'sku': variant.sku,
                                'color': variant.color,
                                'size': variant.size,
                                'quantity': qty,
                            },
                        )
                        if not update_data:
                            updated += 1

            result = {
                'updated': updated,
                'not_found': not_found,
                'errors': errors,
            }
            if updated:
                messages.success(request, f"Pricing updated: {updated} variant(s) updated.")
            for err in errors[:10]:
                messages.warning(request, err)

        except Exception as e:
            messages.error(request, f"Import failed: {str(e)}")

        return redirect('adm_import_branch_stock')

    q = request.GET.get('q', '')
    variants = ProductVariant.objects.filter(is_active=True).select_related(
        'product', 'color', 'size'
    ).prefetch_related(
        Prefetch('branch_stock', queryset=BranchStock.objects.select_related('branch'))
    )
    if q:
        variants = variants.filter(
            Q(barcode__icontains=q) | Q(sku__icontains=q) | Q(product__name__icontains=q)
        )
    variants = variants.order_by('-updated_at')[:100]

    branches = Branch.objects.filter(is_active=True)
    for v in variants:
        v.total_branch_stock = sum(bs.stock for bs in v.branch_stock.all())
        v.branch_stock_list = list(v.branch_stock.all())
        v.discount_amt = v.mrp - v.price if v.mrp > v.price else 0

    ctx = _admin_context('import_export', 'branch_stock')
    ctx.update({
        'result': result,
        'variants': variants,
        'branches': branches,
        'q': q,
    })
    return render(request, 'store/admin_dashboard/import_branch_stock.html', ctx)


@login_required
@user_passes_test(is_admin)
def download_branch_stock_sample(request):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Pricing Update'

    header_font = Font(bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='1E3A5F', end_color='1E3A5F', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='B4C6E7'),
        right=Side(style='thin', color='B4C6E7'),
        top=Side(style='thin', color='B4C6E7'),
        bottom=Side(style='thin', color='B4C6E7'),
    )
    center_align = Alignment(horizontal='center', vertical='center')

    headers = ['Barcode', 'MRP', 'Discount', 'Stock', 'Store ID']
    col_widths = [22, 14, 14, 12, 14]

    for i, (h, w) in enumerate(zip(headers, col_widths), start=1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[chr(64 + i)].width = w

    sample_data = [
        ['194497883373', 2995, 500, 50, 'STORE001'],
        ['194497883380', 3995, 800, 30, 'STORE002'],
    ]
    for row_idx, row_data in enumerate(sample_data, start=2):
        for col_idx, value in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = Font(size=10)
            cell.border = thin_border
            cell.alignment = center_align

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:E{len(sample_data) + 1}'

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="pricing_update_sample.xlsx"'
    return response


# ── ORDERS ─────────────────────────────────────────────────────────────────

# Status groups used by the Order Management tabs. "all" shows everything.
ORDER_TAB_GROUPS = {
    'all': None,
    'pending': ['pending', 'confirmed', 'allocated'],
    'in_progress': ['processing', 'packed', 'shipped', 'out_for_delivery'],
    'completed': ['delivered'],
    'cancelled': ['cancelled'],
}

ORDER_TAB_LABELS = {
    'all': 'All Orders',
    'pending': 'Pending',
    'in_progress': 'In Progress',
    'completed': 'Completed',
    'cancelled': 'Cancelled',
}


def _order_search_q(query):
    return Q(
        order_number__icontains=query
    ) | Q(customer_name__icontains=query) | Q(customer_mobile__icontains=query) | Q(
        user__first_name__icontains=query) | Q(user__last_name__icontains=query) | Q(
        user__username__icontains=query) | Q(user__email__icontains=query) | Q(
        assigned_store__store_code__icontains=query) | Q(
        assigned_store__store_id__icontains=query) | Q(assigned_store__city__icontains=query)


@login_required
@user_passes_test(is_admin)
def order_list(request, status=None):
    from urllib.parse import urlencode

    status = status or request.GET.get('status', 'all')
    if status not in ORDER_TAB_GROUPS:
        status = 'all'
    query = request.GET.get('q', '').strip()

    base = Order.objects.all()
    if query:
        base = base.filter(_order_search_q(query))

    # Counts per tab (respects the active search so tabs stay consistent)
    tab_counts = {}
    for key, group in ORDER_TAB_GROUPS.items():
        qs = base if key == 'all' else base.filter(status__in=group)
        tab_counts[key] = qs.count()

    orders = base.select_related('user', 'assigned_store').prefetch_related(
        Prefetch(
            'items',
            queryset=OrderItem.objects.select_related(
                'product', 'variant__color', 'variant__size'
            ),
        ),
    ).annotate(
        items_count=Count('items', distinct=True),
    )
    if status != 'all':
        orders = orders.filter(status__in=ORDER_TAB_GROUPS[status])
    orders = orders.order_by('-created_at')

    # Pagination
    per_page = 15
    total = orders.count()
    pages = max(1, (total + per_page - 1) // per_page)
    page = int(request.GET.get('page', 1) or 1)
    page = max(1, min(page, pages))
    start = (page - 1) * per_page
    end = min(start + per_page, total)
    page_orders = list(orders[start:end])

    # Pagination links preserving status + search
    def _qs(**extra):
        params = {}
        if status != 'all':
            params['status'] = status
        if query:
            params['q'] = query
        params.update(extra)
        return ('?' + urlencode(params)) if params else ''

    window = []
    for i in range(1, pages + 1):
        if pages <= 7 or i in (1, pages) or abs(i - page) <= 1:
            window.append(i)
    pagination = [
        {'number': i, 'url': _qs(page=i), 'active': i == page}
        for i in window
    ]
    prev_url = _qs(page=page - 1) if page > 1 else None
    next_url = _qs(page=page + 1) if page < pages else None

    tabs = []
    for key in ORDER_TAB_LABELS:
        if key == 'all':
            url = reverse('adm_order_list')
            if query:
                url += '?q=' + urlencode({'q': query})
        else:
            url = reverse('adm_order_status', args=[key])
            if query:
                url += '?q=' + urlencode({'q': query})
        tabs.append({
            'key': key,
            'label': ORDER_TAB_LABELS[key],
            'url': url,
            'count': tab_counts[key],
            'active': status == key,
        })

    ctx = _admin_context('orders', status)
    ctx.update({
        'orders': page_orders,
        'current_status': status,
        'current_label': ORDER_TAB_LABELS[status],
        'query': query,
        'tab_counts': tab_counts,
        'tabs': tabs,
        'page': page,
        'pages': pages,
        'total': total,
        'start': start + 1 if total else 0,
        'end': end,
        'pagination': pagination,
        'prev_url': prev_url,
        'next_url': next_url,
    })
    return render(request, 'store/admin_dashboard/orders.html', ctx)


@login_required
@user_passes_test(is_admin)
def order_detail(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related('user').prefetch_related(
            'items__product', 'items__variant__color', 'items__variant__size'
        ),
        id=order_id
    )
    if request.method == 'POST':
        new_status = request.POST.get('status')
        if new_status == 'cancelled':
            messages.error(
                request,
                'Use "Cancel Shipment & Reallocate" so the shipment is cancelled and stock is handled safely.'
            )
            return redirect('adm_order_detail', order_id=order.id)
        if new_status and new_status in dict(Order.STATUS_CHOICES):
            order.status = new_status
            shipping_map = {
                'shipped': 'shipment_created',
                'out_for_delivery': 'out_for_delivery',
                'delivered': 'delivered',
                'cancelled': 'cancelled',
            }
            if new_status in shipping_map:
                order.shipping_status = shipping_map[new_status]
            order.save()
            messages.success(request, f'Order #{order.order_number} status updated to {new_status}.')
        return redirect('adm_order_detail', order_id=order.id)
    ctx = _admin_context('orders', order.status)
    try:
        shiprocket_data = json.loads(order.shiprocket_response or '{}')
    except (TypeError, ValueError):
        shiprocket_data = {}
    ctx.update({
        'order': order,
        'manifest_url': shiprocket_data.get('manifest_url', ''),
    })
    return render(request, 'store/admin_dashboard/order_detail.html', ctx)


@login_required
@user_passes_test(is_admin)
@require_POST
def create_shiprocket_shipment(request, order_id):
    from .services.shiprocket import ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    if order.status == 'cancelled' or order.assigned_store_id is None:
        messages.error(request, 'Only active orders allocated to a store can be packed.')
        return redirect('adm_order_detail', order_id=order.id)
    if order.shiprocket_order_id or order.shipment_id:
        messages.error(request, 'This order already has a Shiprocket shipment.')
        return redirect('adm_order_detail', order_id=order.id)
    try:
        process_shipment(order)
        order.status = 'packed'
        order.save(update_fields=['status'])
        TrackingHistory.objects.create(
            order=order,
            status='packed',
            remarks='Order packed and shipment processed through Shiprocket.',
        )
        messages.success(
            request,
            f'Shipment created for #{order.order_number}. '
            f'AWB: {order.awb_code}, Courier: {order.courier_name}'
        )
    except ShiprocketPermissionError as e:
        messages.error(
            request,
            'Shiprocket API user is not configured or lacks order creation permission. '
            'Go to Shiprocket → Settings → API → Configure and ensure the API user has '
            '"Create Order" permission enabled.'
        )
    except Exception as e:
        messages.error(
            request,
            f'Shipment creation failed for #{order.order_number}: {str(e)}'
        )
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
@require_POST
def retry_shiprocket_shipment(request, order_id):
    from .services.shiprocket import ShiprocketError

    order = get_object_or_404(Order, id=order_id)
    if not order.shiprocket_order_id or order.awb_code:
        messages.error(request, 'This order is not waiting for courier assignment.')
        return redirect('adm_order_detail', order_id=order.id)
    if order.status == 'cancelled':
        messages.error(request, 'A cancelled order cannot be assigned to a courier.')
        return redirect('adm_order_detail', order_id=order.id)

    try:
        process_shipment(order)
        order.status = 'packed'
        order.save(update_fields=['status'])
        TrackingHistory.objects.create(
            order=order,
            status='packed',
            remarks='Courier assigned and shipment processing resumed through Shiprocket.',
        )
        messages.success(
            request,
            f'Courier assigned for #{order.order_number}. '
            f'AWB: {order.awb_code}, Courier: {order.courier_name}'
        )
    except ShiprocketError as e:
        messages.error(
            request,
            f'Courier assignment failed for #{order.order_number}: {str(e)}'
        )
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
@require_POST
def cancel_and_reallocate_shipment(request, order_id):
    from .services.shiprocket import cancel_shiprocket_order, ShiprocketError

    order = get_object_or_404(Order, id=order_id)
    if not order.shiprocket_order_id:
        messages.error(request, 'This order has no Shiprocket order ID to cancel.')
        return redirect('adm_order_detail', order_id=order.id)
    if order.status in ('cancelled', 'delivered') or order.shipping_status in ('delivered', 'cancelled'):
        messages.error(request, 'This shipment is already cancelled or delivered.')
        return redirect('adm_order_detail', order_id=order.id)

    shiprocket_order_id = order.shiprocket_order_id
    try:
        cancel_shiprocket_order(shiprocket_order_id)
    except ShiprocketError as e:
        messages.error(request, f'Shiprocket cancellation failed for #{order.order_number}: {e}')
        return redirect('adm_order_detail', order_id=order.id)

    with transaction.atomic():
        order = Order.objects.select_for_update().select_related('assigned_store').get(pk=order.pk)
        if order.shiprocket_order_id != shiprocket_order_id:
            messages.error(request, 'The shipment changed while cancellation was processing; check Shiprocket before retrying.')
            return redirect('adm_order_detail', order_id=order.id)
        if order.status in ('cancelled', 'delivered'):
            messages.error(request, 'The order status changed while cancellation was processing.')
            return redirect('adm_order_detail', order_id=order.id)

        previous_store = order.assigned_store
        if previous_store:
            from .inventory import receive_stock
            quantities = {}
            for item in order.items.select_related('product').filter(variant__isnull=False):
                quantities[item.variant_id] = quantities.get(item.variant_id, 0) + item.quantity

            for variant_id, quantity in quantities.items():
                item = order.items.select_related('product', 'variant').get(
                    variant_id=variant_id
                )
                receive_stock(
                    previous_store,
                    item.product,
                    quantity,
                    item.variant,
                    stock_type='return',
                    reference_type='shipment_cancellation',
                    reference_id=shiprocket_order_id,
                    note='Stock restored after cancelling the Shiprocket shipment.',
                    user=request.user,
                )

        order.reassigned_from = previous_store
        order.assigned_store = None
        order.allocated_at = None
        order.status = 'pending'
        order.is_backorder = True
        order.shipping_status = 'cancelled'
        order.shiprocket_order_id = ''
        order.shipment_id = ''
        order.awb_code = ''
        order.courier_name = ''
        order.tracking_number = ''
        order.tracking_url = ''
        order.pickup_status = ''
        order.label_url = ''
        order.invoice_url = ''
        order.shiprocket_response = ''
        order.save(update_fields=[
            'reassigned_from', 'assigned_store', 'allocated_at', 'status', 'is_backorder',
            'shipping_status', 'shiprocket_order_id', 'shipment_id', 'awb_code',
            'courier_name', 'tracking_number', 'tracking_url', 'pickup_status',
            'label_url', 'invoice_url', 'shiprocket_response',
        ])
        TrackingHistory.objects.create(
            order=order,
            status='shipment_cancelled',
            remarks=(
                f'Shiprocket order {shiprocket_order_id} cancelled. '
                f'Stock restored to {previous_store.store_id if previous_store else "no assigned store"}.'
            ),
        )

        next_store, can_fulfill = find_best_store_for_order(order)
        if next_store and can_fulfill:
            allocate_order_to_store(order, next_store)
            messages.success(
                request,
                f'Shipment cancelled and #{order.order_number} reallocated to {next_store.manager_name}.'
            )
        else:
            order.status = 'pending'
            order.is_backorder = True
            order.assigned_store = None
            order.allocated_at = None
            order.save(update_fields=['status', 'is_backorder', 'assigned_store', 'allocated_at'])
            TrackingHistory.objects.create(
                order=order,
                status='backorder',
                remarks='Shipment cancelled; stock restored, but no active store can fulfill the order.',
            )
            messages.warning(
                request,
                f'Shipment cancelled and stock restored, but no active store can fulfill #{order.order_number}.'
            )

    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def sync_shiprocket_tracking(request, order_id):
    from .services.shiprocket import ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    try:
        data = sync_tracking_status(order)
        if data:
            messages.success(
                request,
                f'Tracking synced for #{order.order_number}. '
                f'Status: {order.get_shipping_status_display()}'
            )
        else:
            messages.error(
                request,
                f'No tracking data found for #{order.order_number}.'
            )
    except ShiprocketPermissionError as e:
        messages.error(
            request,
            'Shiprocket API user is not configured or lacks order creation permission.'
        )
    except Exception as e:
        messages.error(
            request,
            f'Sync error for #{order.order_number}: {str(e)}'
        )
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def test_shiprocket_connection(request):
    try:
        from .services.shiprocket import check_config, ShiprocketPermissionError
        import requests
        from django.conf import settings

        config_errors = check_config()
        if config_errors:
            for err in config_errors:
                messages.error(request, err)
            return redirect('adm_dashboard')

        token = _login()
        if not token:
            messages.error(request, 'Shiprocket login failed — no token returned.')
            return redirect('adm_dashboard')

        messages.success(request, f'Step 1 PASS: Auth token received (len={len(token)}).')

        headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'}
        resp = requests.get(
            'https://apiv2.shiprocket.in/v1/external/courier/track/awb/TEST',
            headers=headers, timeout=10
        )
        if resp.status_code == 200:
            messages.success(request, 'Step 2 PASS: Read API (track) works — HTTP 200.')
        else:
            messages.warning(
                request,
                f'Step 2: Read API returned HTTP {resp.status_code}. '
                f'Response: {resp.text[:200]}'
            )

        messages.info(
            request,
            'IMPORTANT: If order creation fails with 403, go to Shiprocket → '
            'Settings → API → Configure → click your API user and enable the '
            '"Orders" module. Or use a permanent API token (Settings → API Tokens) '
            'as SHIPROCKET_API_TOKEN in .env.'
        )

    except ShiprocketPermissionError as e:
        messages.error(
            request,
            'Shiprocket API user is authenticated but lacks order creation permission. '
            'Go to Shiprocket → Settings → API → Configure → click your API user '
            'and ensure the "Orders" module is ENABLED. '
            'Alternatively, use a permanent API token as SHIPROCKET_API_TOKEN in .env.'
        )
    except Exception as e:
        messages.error(request, f'Shiprocket connection error: {str(e)}')
    return redirect('adm_dashboard')


@login_required
@user_passes_test(is_admin)
def check_courier_serviceability(request, order_id):
    from .services.shiprocket import (
        get_courier_serviceability,
        select_lowest_cost_courier,
        ShiprocketPermissionError,
    )
    order = get_object_or_404(Order, id=order_id)
    try:
        data = get_courier_serviceability(order)
        selected = select_lowest_cost_courier(
            data,
            payment_is_cod=order.payment_method == 'cod',
        )
        messages.success(
            request,
            f"Lowest eligible estimate: {selected['courier_name']} "
            f"(ID {selected['courier_id']}) — ₹{selected['total_cost']} "
            f"(ETA: {selected['estimated_delivery_days']} days).",
        )
    except ShiprocketPermissionError:
        messages.error(request, 'Shiprocket API permission error. Check API user permissions.')
    except Exception as e:
        messages.error(request, f'Courier serviceability check failed: {str(e)}')
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def generate_pickup_view(request, order_id):
    from .services.shiprocket import generate_pickup, ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    if not order.shipment_id:
        messages.error(request, f'No shipment_id for #{order.order_number}. Create shipment first.')
        return redirect('adm_order_detail', order_id=order.id)
    try:
        result = generate_pickup(order.shipment_id)
        pickup_response = result.get('response', {})
        if isinstance(pickup_response, dict):
            order.pickup_status = pickup_response.get('status', 'scheduled')
        else:
            order.pickup_status = 'scheduled'
        order.save(update_fields=['pickup_status'])
        messages.success(request, f'Pickup scheduled for #{order.order_number}. Status: {order.pickup_status}')
    except ShiprocketPermissionError:
        messages.error(request, 'Shiprocket API permission error.')
    except Exception as e:
        messages.error(request, f'Pickup generation failed: {str(e)}')
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def generate_manifest_view(request, order_id):
    from .services.shiprocket import generate_manifest, print_manifest, ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    if not order.shipment_id or not order.shiprocket_order_id:
        messages.error(
            request,
            f'No Shiprocket shipment/order for #{order.order_number}. Create shipment first.',
        )
        return redirect('adm_order_detail', order_id=order.id)
    try:
        generate_manifest(order.shipment_id)
        result = print_manifest(order.shiprocket_order_id)
        manifest_url = result.get('manifest_url', '')
        try:
            shiprocket_data = json.loads(order.shiprocket_response or '{}')
        except (TypeError, ValueError):
            shiprocket_data = {}
        shiprocket_data['manifest_url'] = manifest_url
        order.shiprocket_response = json.dumps(shiprocket_data)
        order.save(update_fields=['shiprocket_response'])
        messages.success(request, f'Manifest generated for #{order.order_number}.')
        if manifest_url:
            messages.info(request, f'Manifest URL: {manifest_url}')
    except ShiprocketPermissionError:
        messages.error(request, 'Shiprocket API permission error.')
    except Exception as e:
        messages.error(request, f'Manifest generation failed: {str(e)}')
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def generate_label_view(request, order_id):
    from .services.shiprocket import generate_label, ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    if not order.shipment_id:
        messages.error(request, f'No shipment_id for #{order.order_number}. Create shipment first.')
        return redirect('adm_order_detail', order_id=order.id)
    try:
        result = generate_label(order.shipment_id)
        label_url = result.get('label_url', '')
        order.label_url = label_url
        order.save(update_fields=['label_url'])
        messages.success(request, f'Label generated for #{order.order_number}.')
        if label_url:
            messages.info(request, f'Label URL: {label_url}')
    except ShiprocketPermissionError:
        messages.error(request, 'Shiprocket API permission error.')
    except Exception as e:
        messages.error(request, f'Label generation failed: {str(e)}')
    return redirect('adm_order_detail', order_id=order.id)


@login_required
@user_passes_test(is_admin)
def generate_invoice_view(request, order_id):
    from .services.shiprocket import print_invoice, ShiprocketPermissionError
    order = get_object_or_404(Order, id=order_id)
    if not order.shiprocket_order_id:
        messages.error(request, f'No Shiprocket order for #{order.order_number}. Create order first.')
        return redirect('adm_order_detail', order_id=order.id)
    try:
        result = print_invoice(order.shiprocket_order_id)
        invoice_url = result.get('invoice_url', '')
        order.invoice_url = invoice_url
        order.save(update_fields=['invoice_url'])
        messages.success(request, f'Invoice generated for #{order.order_number}.')
        if invoice_url:
            messages.info(request, f'Invoice URL: {invoice_url}')
    except ShiprocketPermissionError:
        messages.error(request, 'Shiprocket API permission error.')
    except Exception as e:
        messages.error(request, f'Invoice generation failed: {str(e)}')
    return redirect('adm_order_detail', order_id=order.id)


# ── CUSTOMERS ──────────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def customer_list(request):
    q = request.GET.get('q', '')
    customers = User.objects.filter(is_staff=False).annotate(
        order_count=Count('order'),
        total_spent=Sum('order__total_amount', filter=Q(order__payment_status='completed')),
    ).order_by('-date_joined')
    if q:
        customers = customers.filter(
            Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q)
        )
    ctx = _admin_context('customers', 'all')
    ctx.update({'customers': customers, 'q': q})
    return render(request, 'store/admin_dashboard/customers.html', ctx)


# ── ABANDONED CARTS ──────────────────────────────────────────────────────

ABANDONMENT_THRESHOLD_MINUTES = getattr(settings, 'ABANDONMENT_THRESHOLD_MINUTES', 30)


def _detect_abandoned_carts():
    threshold = timezone.now() - timedelta(minutes=ABANDONMENT_THRESHOLD_MINUTES)
    Cart.objects.filter(
        status='active',
        updated_at__lte=threshold,
    ).update(status='abandoned')


def _abandoned_carts_context(request):
    """Build the shared context for the list page and its live-refresh endpoint."""
    _detect_abandoned_carts()

    query = request.GET.get('q', '').strip()

    carts = Cart.objects.filter(status='abandoned')

    if query:
        filters = (
            Q(user__first_name__icontains=query) |
            Q(user__last_name__icontains=query) |
            Q(user__username__icontains=query) |
            Q(user__email__icontains=query) |
            Q(user__profile__phone__icontains=query) |
            Q(product__name__icontains=query)
        )
        # Support searching by cart ID, both "12" and "CART-000012".
        id_text = query[5:].strip() if query.upper().startswith('CART-') else query
        id_text = id_text.lstrip('0') or '0'
        if id_text.isdigit():
            filters |= Q(id=int(id_text))
        carts = carts.filter(filters)

    # One row per customer. Grouping is done BEFORE pagination so counts,
    # page links and the "View Cart" link always match the displayed rows.
    grouped = (
        carts.values('user')
        .annotate(
            item_count=Count('id'),
            total_items=Sum('quantity'),
            total_value=Sum(F('quantity') * Coalesce('variant__price', 'product__price')),
            latest_created=Max('created_at'),
            latest_updated=Max('updated_at'),
            latest_cart_id=Max('id'),
        )
        .order_by('-latest_created')
    )

    per_page = 15
    total = grouped.count()
    pages = max(1, (total + per_page - 1) // per_page)
    try:
        page = int(request.GET.get('page', 1) or 1)
    except (TypeError, ValueError):
        page = 1
    page = max(1, min(page, pages))
    start = (page - 1) * per_page
    end = min(start + per_page, total)
    page_rows = list(grouped[start:end])

    # Fetch customer details in batches (no N+1 queries).
    user_ids = [row['user'] for row in page_rows]
    users = {u.id: u for u in User.objects.filter(id__in=user_ids)}
    profiles = {p.user_id: p for p in UserProfile.objects.filter(user_id__in=user_ids)}
    addresses = {}
    for address in Address.objects.filter(user_id__in=user_ids).order_by('-is_default', '-id'):
        addresses.setdefault(address.user_id, address)

    rows = []
    for group in page_rows:
        user = users.get(group['user'])
        if not user:
            continue
        profile = profiles.get(user.id)
        cart_id = group['latest_cart_id']
        rows.append({
            'id': cart_id,
            'cart_id': f'CART-{cart_id:06d}',
            'user': user,
            'customer_name': user.get_full_name() or user.username,
            'customer_email': user.email or '',
            'customer_phone': profile.phone if profile else '',
            'address': addresses.get(user.id),
            'item_count': group['item_count'] or 0,
            'total_items': group['total_items'] or 0,
            'total_value': group['total_value'] or Decimal('0.00'),
            'created_at': group['latest_created'],
            'updated_at': group['latest_updated'],
        })

    # Pagination links
    def _qs(**extra):
        params = {}
        if query:
            params['q'] = query
        params.update(extra)
        return ('?' + urlencode(params)) if params else ''

    window = []
    for i in range(1, pages + 1):
        if pages <= 7 or i in (1, pages) or abs(i - page) <= 1:
            window.append(i)
    pagination = [
        {'number': i, 'url': _qs(page=i), 'active': i == page}
        for i in window
    ]
    prev_url = _qs(page=page - 1) if page > 1 else None
    next_url = _qs(page=page + 1) if page < pages else None

    ctx = _admin_context('abandoned_carts')
    ctx.update({
        'abandoned_carts': rows,
        'query': query,
        'page': page,
        'pages': pages,
        'total': total,
        'start': start + 1 if total else 0,
        'end': end,
        'pagination': pagination,
        'prev_url': prev_url,
        'next_url': next_url,
    })
    return ctx


@login_required
@user_passes_test(is_admin)
def abandoned_carts(request):
    ctx = _abandoned_carts_context(request)
    response = render(request, 'store/admin_dashboard/abandoned_carts.html', ctx)
    # The list is intentionally live; never let a browser cache a stale view.
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@user_passes_test(is_admin)
def abandoned_carts_refresh(request):
    """Return only the cards/table fragment for background auto-refresh."""
    ctx = _abandoned_carts_context(request)
    html = render(
        request,
        'store/admin_dashboard/includes/abandoned_carts_card.html',
        ctx,
    ).content.decode('utf-8')
    response = JsonResponse({
        'html': html,
        'total': ctx['total'],
        'page': ctx['page'],
        'pages': ctx['pages'],
    })
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@user_passes_test(is_admin)
def abandoned_cart_detail(request, cart_id):
    cart = get_object_or_404(Cart, id=cart_id, status='abandoned')
    profile = UserProfile.objects.filter(user=cart.user).first()
    address = Address.objects.filter(user=cart.user, is_default=True).first()
    if not address:
        address = Address.objects.filter(user=cart.user).first()

    cart_items = Cart.objects.filter(
        user=cart.user, status='abandoned'
    ).select_related('product', 'variant', 'variant__color', 'variant__size')

    items_with_totals = []
    total = Decimal('0.00')
    for item in cart_items:
        _, price = get_product_price_details(item.product, item.variant)
        line_total = price * item.quantity
        total += line_total
        items_with_totals.append({
            'item': item,
            'price': price,
            'line_total': line_total,
        })

    ctx = _admin_context('abandoned_carts')
    ctx.update({
        'cart': cart,
        'cart_items': items_with_totals,
        'profile': profile,
        'address': address,
        'total': total,
    })
    return render(request, 'store/admin_dashboard/abandoned_cart_detail.html', ctx)


# ── MARKETING ──────────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def marketing(request):
    ctx = _admin_context('marketing', None)
    return render(request, 'store/admin_dashboard/marketing.html', ctx)


# ── STORE MANAGEMENT ────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def store_list(request):
    stores = Store.objects.select_related('user').annotate(
        order_count=Count('orders'),
        inventory_count=Count('inventory'),
    ).order_by('manager_name')
    ctx = _admin_context('stores', None)
    ctx.update({'stores': stores})
    return render(request, 'store/admin_dashboard/stores.html', ctx)


@login_required
@user_passes_test(is_admin)
def store_inventory_view(request, store_id):
    store = get_object_or_404(Store, id=store_id)
    branch_stock = BranchStock.objects.filter(
        branch__store_id=store.id,
        variant_id=OuterRef('pk'),
    ).values('variant_id').annotate(total=Sum('stock')).values('total')[:1]
    inventory = ProductVariant.objects.select_related(
        'product', 'color', 'size'
    ).annotate(
        store_quantity=Coalesce(
            Subquery(
                StoreInventory.objects.filter(store=store, variant_id=OuterRef('pk'))
                .values('quantity')[:1]
            ),
            Value(0, output_field=IntegerField()),
        )
    ).annotate(
        branch_quantity=Coalesce(
            Subquery(branch_stock, output_field=IntegerField()),
            Value(0, output_field=IntegerField()),
        ),
        total_quantity=F('store_quantity') + F('branch_quantity'),
    ).order_by('sku')

    if request.method == 'POST':
        variant_id = request.POST.get('variant_id')
        quantity = request.POST.get('quantity', 0)
        if variant_id:
            try:
                quantity = int(quantity)
                if quantity < 0:
                    raise ValueError
                variant = get_object_or_404(ProductVariant, id=variant_id)
                from .inventory import adjust_stock
                adjust_stock(
                    store,
                    variant.product,
                    quantity,
                    variant,
                    reason='physical_count',
                    note='Updated from store inventory.',
                    user=request.user,
                )
                messages.success(request, f'Inventory updated for {variant.sku}')
            except ValueError:
                messages.error(request, 'Quantity must be a non-negative whole number.')
        return redirect('adm_store_inventory', store_id=store.id)

    ctx = _admin_context('stores', 'inventory')
    ctx.update({
        'store': store,
        'inventory': inventory,
    })
    return render(request, 'store/admin_dashboard/store_inventory.html', ctx)


@login_required
@user_passes_test(is_admin)
def store_create(request):
    if request.method == 'POST':
        manager_name = request.POST.get('manager_name', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        phone = request.POST.get('phone', '').strip()
        address = request.POST.get('address', '').strip()
        store_id = request.POST.get('store_id', '').strip()
        store_code = request.POST.get('store_code', '').strip()
        city = request.POST.get('city', '').strip()
        state = request.POST.get('state', '').strip()
        pincode = request.POST.get('pincode', '').strip()
        contact_number = request.POST.get('contact_number', '').strip()
        shiprocket_pickup_location = request.POST.get('shiprocket_pickup_location', '').strip()
        latitude = request.POST.get('latitude', '').strip()
        longitude = request.POST.get('longitude', '').strip()

        errors = []
        if not manager_name:
            errors.append('Manager name is required.')
        if not email:
            errors.append('Email is required.')
        if not password or len(password) < 6:
            errors.append('Password must be at least 6 characters.')
        if not phone:
            errors.append('Phone number is required.')
        if not address:
            errors.append('Address is required.')
        if not store_id:
            errors.append('Store ID is required.')
        if User.objects.filter(email=email).exists():
            errors.append('A user with this email already exists.')
        if Store.objects.filter(store_id=store_id).exists():
            errors.append('This Store ID is already taken.')

        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            username = f"store_{store_id.lower()}"
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=manager_name.split()[0] if manager_name.split() else manager_name,
                last_name=' '.join(manager_name.split()[1:]) if len(manager_name.split()) > 1 else '',
                is_staff=True,
            )
            store_kwargs = {
                'user': user,
                'manager_name': manager_name,
                'email': email,
                'phone': phone,
                'address': address,
                'store_id': store_id,
                'store_code': store_code or None,
                'city': city,
                'state': state,
                'pincode': pincode,
                'contact_number': contact_number,
                'shiprocket_pickup_location': shiprocket_pickup_location,
            }
            if latitude:
                store_kwargs['latitude'] = float(latitude)
            if longitude:
                store_kwargs['longitude'] = float(longitude)
            Store.objects.create(**store_kwargs)
            messages.success(request, f'Store "{manager_name}" created successfully.')
            return redirect('adm_store_list')
    ctx = _admin_context('stores', 'create')
    return render(request, 'store/admin_dashboard/store_form.html', ctx)


@login_required
@user_passes_test(is_admin)
def store_edit(request, store_id):
    store = get_object_or_404(Store, id=store_id)
    if request.method == 'POST':
        store.manager_name = request.POST.get('manager_name', store.manager_name).strip()
        store.phone = request.POST.get('phone', store.phone).strip()
        store.address = request.POST.get('address', store.address).strip()
        store.store_code = request.POST.get('store_code', store.store_code or '').strip() or None
        store.city = request.POST.get('city', store.city).strip()
        store.state = request.POST.get('state', store.state).strip()
        store.pincode = request.POST.get('pincode', store.pincode).strip()
        store.contact_number = request.POST.get('contact_number', store.contact_number).strip()
        store.shiprocket_pickup_location = request.POST.get(
            'shiprocket_pickup_location', store.shiprocket_pickup_location
        ).strip()
        lat = request.POST.get('latitude', '').strip()
        lng = request.POST.get('longitude', '').strip()
        store.latitude = float(lat) if lat else None
        store.longitude = float(lng) if lng else None
        store.is_active = request.POST.get('is_active') == 'on'

        new_email = request.POST.get('email', '').strip()
        if new_email and new_email != store.email:
            if User.objects.filter(email=new_email).exclude(id=store.user_id).exists():
                messages.error(request, 'Email already in use.')
                return redirect('adm_store_edit', store_id=store.id)
            store.email = new_email
            if store.user:
                store.user.email = new_email
                store.user.save()

        password = request.POST.get('password', '')
        if password:
            if len(password) < 6:
                messages.error(request, 'Password must be at least 6 characters.')
                return redirect('adm_store_edit', store_id=store.id)
            if store.user:
                store.user.set_password(password)
                store.user.save()

        store.save()
        messages.success(request, f'Store "{store.manager_name}" updated.')
        return redirect('adm_store_list')
    ctx = _admin_context('stores', 'edit')
    ctx.update({'store': store})
    return render(request, 'store/admin_dashboard/store_form.html', ctx)


# ── ORDER REASSIGNMENT ───────────────────────────────────────────────────

def _release_and_allocate_order(order, new_store=None, user=None):
    """Release stock from the current store, then allocate using the ranking rules."""
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.status in ('cancelled', 'returned'):
            raise ValueError(
                f'Order {locked.order_number} is {locked.status} and cannot be reassigned.'
            )
        previous_store = locked.assigned_store

        if previous_store and locked.allocated_at and not locked.is_backorder:
            from .inventory import receive_stock
            quantities = {}
            for item in locked.items.select_related('product', 'variant').filter(
                variant__isnull=False
            ):
                entry = quantities.get(item.variant_id)
                if entry is None:
                    quantities[item.variant_id] = [item, item.quantity]
                else:
                    entry[1] += item.quantity
            for item, quantity in quantities.values():
                receive_stock(
                    previous_store,
                    item.product,
                    quantity,
                    item.variant,
                    stock_type='return',
                    reference_type='order_reallocation',
                    reference_id=locked.order_number,
                    note='Stock restored before reallocation.',
                    user=user,
                )

        if previous_store:
            locked.reassigned_from = previous_store
        locked.assigned_store = None
        locked.allocated_at = None
        locked.is_backorder = False
        locked.status = 'pending'
        locked.save(update_fields=[
            'reassigned_from', 'assigned_store', 'allocated_at',
            'is_backorder', 'status',
        ])
        return allocate_order_to_store(locked, new_store)


@login_required
@user_passes_test(is_admin)
def reassign_order(request, order_id):
    order = get_object_or_404(Order.objects.prefetch_related('items__variant'), id=order_id)
    if request.method == 'POST':
        new_store_id = request.POST.get('store_id')
        if new_store_id:
            new_store = get_object_or_404(Store, id=new_store_id)
            selected_can_fulfill = get_store_fulfillment(order, new_store)['can_fulfill']
            fallback_used = not selected_can_fulfill
            try:
                if selected_can_fulfill:
                    allocated_store, can_fulfill = _release_and_allocate_order(
                        order, new_store, request.user
                    )
                else:
                    allocated_store, can_fulfill = _release_and_allocate_order(
                        order, user=request.user
                    )
                if not can_fulfill and not fallback_used:
                    # Stock changed between the availability check and the
                    # allocation; retry against every active store.
                    allocated_store, can_fulfill = _release_and_allocate_order(
                        order, user=request.user
                    )
                    fallback_used = True
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('adm_order_detail', order_id=order.id)

            if allocated_store and can_fulfill:
                if fallback_used and allocated_store.pk != new_store.pk:
                    messages.success(
                        request,
                        f'{new_store.manager_name} does not have enough stock; '
                        f'#{order.order_number} was auto-assigned to '
                        f'{allocated_store.manager_name} instead.'
                    )
                else:
                    messages.success(
                        request,
                        f'Order #{order.order_number} reassigned to '
                        f'{allocated_store.manager_name}.'
                    )
            else:
                messages.warning(
                    request,
                    f'Neither {new_store.manager_name} nor any other active store '
                    f'has enough stock for #{order.order_number}; it remains unassigned.'
                )
        return redirect('adm_order_detail', order_id=order.id)

    stores = Store.objects.filter(is_active=True).exclude(id=order.assigned_store_id)
    store_availability = get_store_availability(order, stores)
    items_by_variant = {
        item.variant_id: item
        for item in order.items.select_related('variant', 'product')
        if item.variant_id
    }
    for entry in store_availability:
        entry['lines'] = [
            {
                'item': items_by_variant.get(variant_id),
                'required': quantity,
                'available': entry['available'].get(variant_id, 0),
                'shortfall': entry['shortfalls'].get(variant_id, 0),
            }
            for variant_id, quantity in entry['required'].items()
        ]
        entry['shortfall_total'] = sum(entry['shortfalls'].values())
    ctx = _admin_context('orders', order.status)
    ctx.update({
        'order': order,
        'stores': stores,
        'store_availability': store_availability,
    })
    return render(request, 'store/admin_dashboard/reassign_order.html', ctx)


@login_required
@user_passes_test(is_admin)
def auto_reassign_order(request, order_id):
    """Assign (or reassign) an order to the best store with available stock."""
    order = get_object_or_404(Order, id=order_id)
    if order.status in ('delivered', 'returned'):
        messages.error(request, 'Completed orders cannot be reassigned.')
        return redirect('adm_order_detail', order_id=order.id)

    try:
        next_store, can_fulfill = _release_and_allocate_order(
            order, user=request.user
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('adm_order_detail', order_id=order.id)

    if next_store and can_fulfill:
        messages.success(
            request,
            f'Order #{order.order_number} auto-assigned to {next_store.manager_name}.'
        )
    else:
        messages.warning(
            request,
            f'No active store has sufficient inventory for #{order.order_number}.'
        )
    return redirect('adm_order_detail', order_id=order.id)


# ── REPORTS ─────────────────────────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def reports(request):
    from django.db.models import Count, Sum, Q

    total_revenue = Order.objects.filter(payment_status='completed').aggregate(
        total=Sum('total_amount')
    )['total'] or 0
    total_products = Product.objects.count()
    total_orders = Order.objects.count()
    total_customers = User.objects.filter(is_staff=False).count()

    monthly_revenue = (
        Order.objects.filter(payment_status='completed')
        .annotate(month=TruncMonth('created_at'))
        .values('month')
        .annotate(total=Sum('total_amount'))
        .order_by('-month')[:12]
    )

    orders_by_status = (
        Order.objects.values('status')
        .annotate(count=Count('id'))
        .order_by('status')
    )

    top_products = (
        OrderItem.objects.values('product__name', 'product__sku')
        .annotate(total_qty=Sum('quantity'), total_rev=Sum('price'))
        .order_by('-total_qty')[:10]
    )

    # ── Order Allocation Dashboard Reports ──────────────────────────────
    orders_per_store = get_orders_per_store()
    pending_allocations = Order.objects.filter(status='pending', assigned_store__isnull=True).count()
    backorder_count = Order.objects.filter(is_backorder=True).count()

    store_sales = Store.objects.filter(is_active=True).annotate(
        order_count=Count('orders', filter=Q(orders__payment_status='completed')),
        total_sales=Sum('orders__total_amount', filter=Q(orders__payment_status='completed')),
    ).order_by('-total_sales')

    delivered_count = Order.objects.filter(status='delivered').count()
    returns_count = Order.objects.filter(status='returned').count()

    low_stock_items = get_low_stock_alerts(threshold=5)[:20]

    ctx = _admin_context('reports', None)
    ctx.update({
        'total_revenue': total_revenue,
        'total_products': total_products,
        'total_orders': total_orders,
        'total_customers': total_customers,
        'monthly_revenue': list(monthly_revenue),
        'orders_by_status': list(orders_by_status),
        'top_products': top_products,
        # Allocation reports
        'orders_per_store': orders_per_store,
        'pending_allocations': pending_allocations,
        'backorder_count': backorder_count,
        'store_sales': store_sales,
        'delivered_count': delivered_count,
        'returns_count': returns_count,
        'low_stock_items': low_stock_items,
    })
    return render(request, 'store/admin_dashboard/reports.html', ctx)


# ── WEBSITE CONTENT MANAGEMENT ─────────────────────────────────────────────

@login_required
@user_passes_test(is_admin)
def website_content(request):
    banners = HomeBanner.objects.all()
    sections = HomeSection.objects.all()
    ctx = _admin_context('website', None)
    ctx.update({'banners': banners, 'sections': sections})
    return render(request, 'store/admin_dashboard/website_content.html', ctx)


@login_required
@user_passes_test(is_admin)
def banner_create(request):
    if request.method == 'POST':
        title = request.POST.get('title', '')
        subtitle = request.POST.get('subtitle', '')
        link_url = request.POST.get('link_url', '/products/')
        sort_order = int(request.POST.get('sort_order', 0))
        is_active = 'is_active' in request.POST
        image = request.FILES.get('image')
        mobile_image = request.FILES.get('mobile_image')
        if image:
            HomeBanner.objects.create(
                title=title, subtitle=subtitle, link_url=link_url,
                sort_order=sort_order, is_active=is_active,
                image=image, mobile_image=mobile_image,
            )
            messages.success(request, 'Banner created successfully.')
            return redirect('adm_website_content')
        messages.error(request, 'Banner image is required.')
    return redirect('adm_website_content')


@login_required
@user_passes_test(is_admin)
def banner_edit(request, banner_id):
    banner = get_object_or_404(HomeBanner, id=banner_id)
    if request.method == 'POST':
        banner.title = request.POST.get('title', '')
        banner.subtitle = request.POST.get('subtitle', '')
        banner.link_url = request.POST.get('link_url', '/products/')
        banner.sort_order = int(request.POST.get('sort_order', 0))
        banner.is_active = 'is_active' in request.POST
        if request.FILES.get('image'):
            banner.image = request.FILES['image']
        if request.FILES.get('mobile_image'):
            banner.mobile_image = request.FILES['mobile_image']
        banner.save()
        messages.success(request, 'Banner updated successfully.')
    return redirect('adm_website_content')


@login_required
@user_passes_test(is_admin)
def banner_delete(request, banner_id):
    banner = get_object_or_404(HomeBanner, id=banner_id)
    banner.delete()
    messages.success(request, 'Banner deleted.')
    return redirect('adm_website_content')


@login_required
@user_passes_test(is_admin)
def section_create(request):
    if request.method == 'POST':
        title = request.POST.get('title', '')
        subtitle = request.POST.get('subtitle', '')
        section_type = request.POST.get('section_type', 'text_image')
        description = request.POST.get('description', '')
        button_text = request.POST.get('button_text', '')
        button_url = request.POST.get('button_url', '/')
        custom_html = request.POST.get('custom_html', '')
        sort_order = int(request.POST.get('sort_order', 0))
        position = request.POST.get('position', 'bottom')
        is_active = 'is_active' in request.POST
        image = request.FILES.get('image')
        HomeSection.objects.create(
            title=title, subtitle=subtitle, section_type=section_type,
            description=description, button_text=button_text,
            button_url=button_url, custom_html=custom_html,
            sort_order=sort_order, position=position, is_active=is_active,
            image=image,
        )
        messages.success(request, 'Section created successfully.')
    return redirect('adm_website_content')


@login_required
@user_passes_test(is_admin)
def section_edit(request, section_id):
    section = get_object_or_404(HomeSection, id=section_id)
    if request.method == 'POST':
        section.title = request.POST.get('title', '')
        section.subtitle = request.POST.get('subtitle', '')
        section.section_type = request.POST.get('section_type', 'text_image')
        section.description = request.POST.get('description', '')
        section.button_text = request.POST.get('button_text', '')
        section.button_url = request.POST.get('button_url', '/')
        section.custom_html = request.POST.get('custom_html', '')
        section.sort_order = int(request.POST.get('sort_order', 0))
        section.position = request.POST.get('position', 'bottom')
        section.is_active = 'is_active' in request.POST
        if request.FILES.get('image'):
            section.image = request.FILES['image']
        section.save()
        messages.success(request, 'Section updated successfully.')
    return redirect('adm_website_content')


@login_required
@user_passes_test(is_admin)
def section_delete(request, section_id):
    section = get_object_or_404(HomeSection, id=section_id)
    section.delete()
    messages.success(request, 'Section deleted.')
    return redirect('adm_website_content')
