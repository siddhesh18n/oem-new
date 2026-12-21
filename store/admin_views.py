import os
import json
import csv
import io
import openpyxl
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.db.models import Q, Count, Sum, Prefetch
from django.http import JsonResponse, HttpResponse
from django.conf import settings
from .models import *
from .forms import *
from .import_utils import import_products_from_file


def is_admin(user):
    return user.is_staff


def _admin_context():
    return {'admin_section': 'dashboard'}


# ── DASHBOARD ──

@login_required
@user_passes_test(is_admin)
def dashboard(request):
    total_products = Product.objects.count()
    total_variants = ProductVariant.objects.count()
    total_brands = Brand.objects.filter(is_active=True).count()
    total_categories = MainCategory.objects.filter(is_active=True).count()
    total_stock = ProductVariant.objects.aggregate(Sum('stock'))['stock__sum'] or 0
    low_stock = ProductVariant.objects.filter(stock__lte=5, is_active=True).count()
    out_of_stock = ProductVariant.objects.filter(stock=0, is_active=True).count()
    delisted_count = Product.objects.filter(status='delisted').count()
    total_orders = Order.objects.count()
    total_users = User.objects.filter(is_staff=False).count()
    total_revenue = Order.objects.filter(payment_status='completed').aggregate(
        total=Sum('total_amount')
    )['total'] or 0

    recent_orders = Order.objects.select_related('user').order_by('-created_at')[:10]
    low_stock_variants = ProductVariant.objects.filter(
        stock__lte=5, is_active=True
    ).select_related('product', 'color', 'size')[:10]

    return render(request, 'store/admin/dashboard.html', {
        'admin_section': 'dashboard',
        'total_products': total_products,
        'total_variants': total_variants,
        'total_brands': total_brands,
        'total_categories': total_categories,
        'total_stock': total_stock,
        'low_stock': low_stock,
        'out_of_stock': out_of_stock,
        'delisted_count': delisted_count,
        'total_orders': total_orders,
        'total_users': total_users,
        'total_revenue': total_revenue,
        'recent_orders': recent_orders,
        'low_stock_variants': low_stock_variants,
    })


# ── ADD PRODUCT ──

@login_required
@user_passes_test(is_admin)
def add_product(request):
    brands = Brand.objects.filter(is_active=True).order_by('name')
    categories = MainCategory.objects.filter(is_active=True).order_by('sort_order', 'name')
    subcategories = SubCategory.objects.filter(is_active=True).order_by('name')
    colors = Color.objects.all().order_by('sort_order', 'name')
    sizes = Size.objects.all().order_by('sort_order')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        brand_id = request.POST.get('brand')
        category_id = request.POST.get('category')
        subcategory_id = request.POST.get('subcategory')
        gender = request.POST.get('gender', '')
        sku = request.POST.get('sku', '').strip()
        description = request.POST.get('description', '').strip()
        selected_colors = request.POST.getlist('colors')
        selected_sizes = request.POST.getlist('sizes')

        if not name:
            messages.error(request, 'Product name is required.')
            return redirect('admin_add_product')

        brand_ref = Brand.objects.filter(id=brand_id).first() if brand_id else None
        subcategory = SubCategory.objects.filter(id=subcategory_id).first() if subcategory_id else None

        product = Product.objects.create(
            name=name,
            brand_ref=brand_ref,
            sub_category=subcategory,
            gender=gender,
            sku=sku or None,
            description=description,
            is_active=True,
            status='active',
        )

        # Create variants for each color-size combo
        for color_id in selected_colors:
            color = Color.objects.filter(id=color_id).first()
            for size_id in selected_sizes:
                size = Size.objects.filter(id=size_id).first()
                variant_sku = f"{sku or 'VAR'}-{color_id}-{size_id}" if not (color_id and size_id) else None
                ProductVariant.objects.create(
                    product=product,
                    color=color,
                    size=size,
                    sku=variant_sku or f"{product.id}-{color_id}-{size_id}",
                    price=0,
                    mrp=0,
                    stock=0,
                )

        # Handle image uploads
        images = request.FILES.getlist('images')
        for i, img in enumerate(images):
            ProductImage.objects.create(
                product=product,
                image=img,
                is_primary=(i == 0),
                sort_order=i,
            )

        messages.success(request, f'Product "{name}" created with {len(selected_colors) * len(selected_sizes)} variants.')
        return redirect('admin_product_list')

    return render(request, 'store/admin/add_product.html', {
        'admin_section': 'add_product',
        'brands': brands,
        'categories': categories,
        'subcategories': subcategories,
        'colors': colors,
        'sizes': sizes,
    })


# ── PRODUCT LIST ──

@login_required
@user_passes_test(is_admin)
def product_list(request):
    q = request.GET.get('q', '')
    status_filter = request.GET.get('status', '')
    brand_filter = request.GET.get('brand', '')
    parent_cat = request.GET.get('parent_category', '')
    child_cat = request.GET.get('child_category', '')
    gender_filter = request.GET.get('gender', '')
    color_filter = request.GET.get('color', '')
    size_filter = request.GET.get('size', '')
    price_min = request.GET.get('price_min', '')
    price_max = request.GET.get('price_max', '')

    products = Product.objects.all().select_related('brand_ref', 'sub_category__main_category').prefetch_related(
        Prefetch('variant_images', queryset=ProductImage.objects.filter(is_primary=True)),
        Prefetch('variants', queryset=ProductVariant.objects.filter(is_active=True).select_related('color', 'size')),
    ).order_by('-created_at')

    if q:
        products = products.filter(
            Q(name__icontains=q) | Q(sku__icontains=q) | Q(brand_ref__name__icontains=q)
        )
    if status_filter:
        products = products.filter(status=status_filter)
    if brand_filter:
        products = products.filter(brand_ref_id=brand_filter)
    if parent_cat:
        products = products.filter(sub_category__main_category_id=parent_cat)
    if child_cat:
        products = products.filter(sub_category_id=child_cat)
    if gender_filter:
        products = products.filter(gender=gender_filter)
    if color_filter:
        products = products.filter(variants__color_id=color_filter).distinct()
    if size_filter:
        products = products.filter(variants__size_id=size_filter).distinct()

    product_data = []
    for p in products:
        primary_img = p.variant_images.first()
        total_stock = sum(v.stock for v in p.variants.all())
        colors = list(set(v.color.name for v in p.variants.all() if v.color))
        sizes = list(set(v.size.name for v in p.variants.all() if v.size))
        prices = [v.price for v in p.variants.all() if v.price]
        min_price = min(prices) if prices else p.price
        max_price = max(prices) if prices else p.price

        if price_min:
            try: min_price_val = float(price_min)
            except: min_price_val = None
            if min_price_val is not None and min_price < min_price_val:
                continue
        if price_max:
            try: max_price_val = float(price_max)
            except: max_price_val = None
            if max_price_val is not None and max_price > max_price_val:
                continue

        product_data.append({
            'id': p.id,
            'name': p.name,
            'sku': p.sku or '-',
            'brand': p.brand_ref.name if p.brand_ref else '-',
            'category': p.sub_category.name if p.sub_category else '-',
            'parent_category': p.sub_category.main_category.name if p.sub_category and p.sub_category.main_category else '-',
            'status': p.status,
            'is_active': p.is_active,
            'total_stock': total_stock,
            'price': str(min_price),
            'colors': ', '.join(colors),
            'sizes': ', '.join(sizes),
            'gender': p.gender,
            'image': primary_img.image.url if primary_img and primary_img.image else '',
        })

    brands = Brand.objects.filter(is_active=True).order_by('name')
    parent_categories = MainCategory.objects.filter(is_active=True).order_by('name')
    child_categories = SubCategory.objects.filter(is_active=True).order_by('name')
    colors = Color.objects.all().order_by('name')
    sizes = Size.objects.all().order_by('sort_order')
    gender_choices = ['men', 'women', 'kids', 'unisex']

    return render(request, 'store/admin/product_list.html', {
        'admin_section': 'product_list',
        'products': product_data,
        'brands': brands,
        'parent_categories': parent_categories,
        'child_categories': child_categories,
        'colors': colors,
        'sizes': sizes,
        'gender_choices': gender_choices,
        'q': q,
        'status_filter': status_filter,
        'brand_filter': brand_filter,
        'parent_cat': parent_cat,
        'child_cat': child_cat,
        'gender_filter': gender_filter,
        'color_filter': color_filter,
        'size_filter': size_filter,
        'price_min': price_min,
        'price_max': price_max,
    })


# ── PRODUCT VARIANTS ──

@login_required
@user_passes_test(is_admin)
def product_variants(request):
    q = request.GET.get('q', '')
    variants = ProductVariant.objects.select_related('product', 'color', 'size').order_by('-created_at')

    if q:
        variants = variants.filter(
            Q(sku__icontains=q) |
            Q(barcode__icontains=q) |
            Q(product__name__icontains=q)
        )

    return render(request, 'store/admin/product_variants.html', {
        'admin_section': 'product_variants',
        'variants': variants,
        'q': q,
    })


# ── BARCODE SEARCH ──

@login_required
@user_passes_test(is_admin)
def barcode_search(request):
    result = None
    barcode = ''

    if request.method == 'POST' or request.GET.get('barcode'):
        barcode = request.POST.get('barcode', '') or request.GET.get('barcode', '')
        variant = ProductVariant.objects.filter(
            barcode=barcode
        ).select_related('product', 'color', 'size').first()

        if variant:
            branch_stock = BranchStock.objects.filter(variant=variant).select_related('branch')
            stock_by_branch = {bs.branch.name: bs.stock for bs in branch_stock}
            total = sum(stock_by_branch.values()) + variant.stock
            result = {
                'found': True,
                'product_name': variant.product.name,
                'color': variant.color.name if variant.color else '-',
                'size': variant.size.name if variant.size else '-',
                'price': str(variant.price),
                'branch_stock': stock_by_branch,
                'total_stock': total,
                'barcode': variant.barcode,
                'sku': variant.sku,
            }
        else:
            result = {'found': False, 'barcode': barcode}

    return render(request, 'store/admin/barcode_search.html', {
        'admin_section': 'barcode_search',
        'result': result,
        'barcode': barcode,
    })


# ── BRANCH INVENTORY ──

@login_required
@user_passes_test(is_admin)
def branch_inventory(request):
    branches = Branch.objects.filter(is_active=True).select_related('store')
    stores = Store.objects.filter(is_active=True).order_by('store_id')
    q = request.GET.get('q', '')
    branch_stocks = BranchStock.objects.select_related('branch', 'variant__product', 'variant__color', 'variant__size')

    if q:
        branch_stocks = branch_stocks.filter(
            Q(variant__barcode__icontains=q) |
            Q(variant__sku__icontains=q) |
            Q(variant__product__name__icontains=q)
        )

    if request.method == 'POST':
        if request.POST.get('action') == 'map_branch':
            branch = get_object_or_404(
                Branch,
                pk=request.POST.get('branch_id'),
                is_active=True,
            )
            store_id = request.POST.get('store_id')
            store = get_object_or_404(Store, pk=store_id, is_active=True) if store_id else None
            branch.store = store
            branch.save(update_fields=['store'])
            if store:
                messages.success(request, f'{branch.name} is mapped to {store.manager_name}.')
            else:
                messages.success(request, f'{branch.name} is no longer mapped to a store.')
            return redirect('admin_branch_inventory')

        barcode = request.POST.get('barcode', '').strip()
        stock_updates = {}
        for key, value in request.POST.items():
            if key.startswith('stock_'):
                branch_id = key.replace('stock_', '')
                stock_updates[branch_id] = int(value) if value.strip() else 0

        if barcode and stock_updates:
            variant = ProductVariant.objects.filter(barcode=barcode).first()
            if variant:
                for branch_id, stock in stock_updates.items():
                    BranchStock.objects.update_or_create(
                        branch_id=branch_id,
                        variant=variant,
                        defaults={'stock': stock},
                    )
                messages.success(request, f'Stock updated for barcode {barcode}')
            else:
                messages.error(request, f'No variant found with barcode {barcode}')
        return redirect('admin_branch_inventory')

    return render(request, 'store/admin/branch_inventory.html', {
        'admin_section': 'branch_inventory',
        'branches': branches,
        'stores': stores,
        'branch_stocks': branch_stocks,
        'q': q,
    })


# ── BULK STOCK UPDATE ──

@login_required
@user_passes_test(is_admin)
def bulk_stock_update(request):
    if request.method == 'POST' and request.FILES.get('file'):
        file = request.FILES['file']
        ext = os.path.splitext(file.name)[1].lower()
        updated = 0
        errors = []

        try:
            if ext == '.csv':
                decoded = file.read().decode('utf-8')
                reader = csv.DictReader(io.StringIO(decoded))
                for row in reader:
                    barcode = row.get('Barcode', '').strip()
                    stock_str = row.get('Stock', '').strip()
                    if barcode and stock_str:
                        variant = ProductVariant.objects.filter(barcode=barcode).first()
                        if variant:
                            variant.stock = int(stock_str)
                            variant.save()
                            updated += 1
                        else:
                            errors.append(f'No variant for barcode: {barcode}')
            elif ext == '.xlsx':
                wb = openpyxl.load_workbook(file)
                ws = wb.active
                rows = list(ws.iter_rows(min_row=2, values_only=True))
                for row in rows:
                    if len(row) >= 2 and row[0] and row[1]:
                        barcode = str(row[0]).strip()
                        stock_str = str(row[1]).strip()
                        variant = ProductVariant.objects.filter(barcode=barcode).first()
                        if variant:
                            variant.stock = int(float(stock_str))
                            variant.save()
                            updated += 1
                        else:
                            errors.append(f'No variant for barcode: {barcode}')
        except Exception as e:
            errors.append(str(e))

        if updated:
            messages.success(request, f'Updated {updated} variants.')
        for err in errors[:10]:
            messages.warning(request, err)
        return redirect('admin_bulk_stock_update')

    return render(request, 'store/admin/bulk_stock_update.html', {
        'admin_section': 'bulk_stock_update',
    })


# ── DELISTED PRODUCTS ──

@login_required
@user_passes_test(is_admin)
def delisted_products(request):
    products = Product.objects.filter(status='delisted').select_related('brand_ref').order_by('-updated_at')
    return render(request, 'store/admin/delisted_products.html', {
        'admin_section': 'delisted_products',
        'products': products,
    })


# ── IMPORT PRODUCTS ──

@login_required
@user_passes_test(is_admin)
def import_products(request):
    import_result = None
    if request.method == 'POST' and request.FILES.get('import_file'):
        file = request.FILES['import_file']
        ext = os.path.splitext(file.name)[1].lower()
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
                messages.success(
                    request,
                    f"Import complete: {result.get('created', 0)} created, "
                    f"{result.get('updated', 0)} updated, "
                    f"{result.get('variants_created', 0)} variants created, "
                    f"{result.get('variants_updated', 0)} variants updated, "
                    f"{result.get('images_downloaded', 0)} images downloaded."
                )
            if result.get('errors'):
                for err in result['errors'][:10]:
                    messages.warning(request, err)
                if len(result['errors']) > 10:
                    messages.warning(request, f"... and {len(result['errors']) - 10} more errors.")
            return redirect('admin_import_products')

    recent_logs = ImportLog.objects.select_related('user').all()[:10]
    return render(request, 'store/admin/import_products.html', {
        'admin_section': 'import_products',
        'import_result': import_result,
        'recent_logs': recent_logs,
    })


# ── DOWNLOAD SAMPLE ──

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


# ── DOWNLOAD ERROR REPORT ──

@login_required
@user_passes_test(is_admin)
def download_error_report(request, log_id):
    log = get_object_or_404(ImportLog, id=log_id)
    response = HttpResponse(log.error_report, content_type='text/plain')
    response['Content-Disposition'] = f'attachment; filename="import_errors_{log.id}.txt"'
    return response


# ── IMPORT LOGS ──

@login_required
@user_passes_test(is_admin)
def import_logs(request):
    logs = ImportLog.objects.select_related('user').all()[:100]
    return render(request, 'store/admin/import_logs.html', {
        'admin_section': 'import_logs',
        'logs': logs,
    })


# ── PRODUCT ACTIONS (AJAX) ──

@login_required
@user_passes_test(is_admin)
def product_action(request, product_id, action):
    product = get_object_or_404(Product, id=product_id)

    if action == 'view':
        return redirect('product_detail', product_id=product.id)

    elif action == 'edit':
        if request.method == 'POST':
            product.name = request.POST.get('name', product.name)
            product.description = request.POST.get('description', product.description)
            product.is_active = request.POST.get('is_active') == '1'
            product.status = request.POST.get('status', product.status)
            brand_id = request.POST.get('brand')
            if brand_id:
                product.brand_ref = Brand.objects.filter(id=brand_id).first()
            cat_id = request.POST.get('subcategory')
            if cat_id:
                product.sub_category = SubCategory.objects.filter(id=cat_id).first()
            product.save()
            messages.success(request, f'Product "{product.name}" updated.')
            return redirect('admin_product_list')

        brands = Brand.objects.filter(is_active=True)
        categories = MainCategory.objects.filter(is_active=True)
        return render(request, 'store/admin/edit_product.html', {
            'admin_section': 'product_list',
            'product': product,
            'brands': brands,
            'categories': categories,
        })

    elif action == 'duplicate':
        new_product = Product.objects.get(id=product.id)
        new_product.pk = None
        new_product.id = None
        new_product.name = f"{product.name} (Copy)"
        new_product.sku = None
        new_product.slug = ''
        new_product.is_active = True
        new_product.status = 'active'
        new_product.save()

        for variant in product.variants.all():
            new_variant = ProductVariant.objects.get(id=variant.id)
            new_variant.pk = None
            new_variant.id = None
            new_variant.product = new_product
            new_variant.sku = f"COPY-{variant.sku}" if variant.sku else None
            new_variant.save()

        messages.success(request, f'Product duplicated as "{new_product.name}".')
        return redirect('admin_product_list')

    elif action == 'delist':
        product.status = 'delisted'
        product.is_active = False
        product.save()
        messages.success(request, f'"{product.name}" has been delisted.')
        return redirect('admin_product_list')

    elif action == 'activate':
        product.status = 'active'
        product.is_active = True
        product.save()
        messages.success(request, f'"{product.name}" has been activated.')
        return redirect('admin_product_list')

    return redirect('admin_product_list')
