from django.contrib import admin
from django.contrib.admin import SimpleListFilter
from django.urls import path, reverse
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.db.models import Count, Sum, Q, Prefetch
from django import forms
from .models import *
from .forms import ProductImportForm
from .import_utils import import_products_from_file
import os
import zipfile
import io
from PIL import Image as PILImage


# ─── Bulk Image Upload Form ─────────────────────────────────────────────────

class BulkImageUploadForm(forms.Form):
    product = forms.ModelChoiceField(queryset=Product.objects.all(), required=False, label='Assign to Product')
    color = forms.ModelChoiceField(queryset=Color.objects.all(), required=False, label='Assign to Color')


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(admin.ModelAdmin):
    list_display = ('email', 'is_active', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('email',)
    readonly_fields = ('email', 'created_at')


# ─── Inlines ────────────────────────────────────────────────────────────────

class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ['image', 'color', 'is_primary', 'sort_order', 'image_preview']
    readonly_fields = ['image_preview']
    autocomplete_fields = ['color', 'variant']

    def image_preview(self, obj):
        if obj.image:
            return format_html('<img src="{}" width="100" height="100" style="object-fit:cover;border-radius:6px;" />', obj.image.url)
        return '-'


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 1
    fields = ['sku', 'color', 'size', 'price', 'mrp', 'stock', 'barcode', 'image', 'image_tag', 'is_active']
    readonly_fields = ['image_tag']
    autocomplete_fields = ['color', 'size']
    show_change_link = True

    def image_tag(self, obj):
        if obj.image:
            return format_html('<img src="{}" width="60" height="60" style="object-fit:cover;border-radius:4px;" />', obj.image.url)
        return '-'


# ─── Filters ────────────────────────────────────────────────────────────────

class ParentCategoryFilter(SimpleListFilter):
    title = 'Parent Category'
    parameter_name = 'parent_category'

    def lookups(self, request, model_admin):
        return list(Category.objects.filter(parent__isnull=True).values_list('id', 'name'))

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(category_id=self.value()).union(
                queryset.filter(category__parent_id=self.value())
            )
        return queryset


class ChildCategoryFilter(SimpleListFilter):
    title = 'Child Category'
    parameter_name = 'child_category'

    def lookups(self, request, model_admin):
        return list(Category.objects.filter(parent__isnull=False).values_list('id', 'name'))

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(category_id=self.value())
        return queryset


class GenderFilter(SimpleListFilter):
    title = 'Gender'
    parameter_name = 'gender'

    def lookups(self, request, model_admin):
        genders = Product.objects.exclude(gender='').values_list('gender', flat=True).distinct()
        return [(g, g) for g in genders if g]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(gender=self.value())
        return queryset


class VariantCountFilter(SimpleListFilter):
    title = 'Variant Status'
    parameter_name = 'variant_status'

    def lookups(self, request, model_admin):
        return [
            ('has', 'Has Variants'),
            ('none', 'No Variants'),
        ]

    def queryset(self, request, queryset):
        if self.value() == 'has':
            return queryset.annotate(vcount=Count('variants')).filter(vcount__gt=0)
        if self.value() == 'none':
            return queryset.annotate(vcount=Count('variants')).filter(vcount=0)
        return queryset


class StockFilter(SimpleListFilter):
    title = 'Stock Status'
    parameter_name = 'stock_status'

    def lookups(self, request, model_admin):
        return [
            ('in_stock', 'In Stock'),
            ('low_stock', 'Low Stock (≤5)'),
            ('out_of_stock', 'Out of Stock'),
        ]

    def queryset(self, request, queryset):
        if self.value() == 'in_stock':
            return queryset.filter(stock__gt=0)
        if self.value() == 'low_stock':
            return queryset.filter(stock__gt=0, stock__lte=5)
        if self.value() == 'out_of_stock':
            return queryset.filter(stock=0)
        return queryset


class VariantStockFilter(SimpleListFilter):
    title = 'Stock Status'
    parameter_name = 'stock_status'

    def lookups(self, request, model_admin):
        return [
            ('in_stock', 'In Stock'),
            ('low_stock', 'Low Stock (≤5)'),
            ('out_of_stock', 'Out of Stock'),
        ]

    def queryset(self, request, queryset):
        if self.value() == 'in_stock':
            return queryset.filter(stock__gt=0)
        if self.value() == 'low_stock':
            return queryset.filter(stock__gt=0, stock__lte=5)
        if self.value() == 'out_of_stock':
            return queryset.filter(stock=0)
        return queryset


# ─── Admin Registrations ────────────────────────────────────────────────────

@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'logo_tag', 'banner_preview', 'is_active', 'product_count']
    list_filter = ['is_active']
    search_fields = ['name']
    prepopulated_fields = {'slug': ('name',)}
    list_editable = ['is_active']
    list_per_page = 50
    readonly_fields = ['logo_tag', 'banner_preview']

    fieldsets = [
        ('Basic Information', {
            'fields': ['name', 'slug', 'description', 'is_active']
        }),
        ('Images', {
            'fields': ['logo', 'logo_tag', 'image', 'banner_preview']
        }),
        ('SEO', {
            'fields': ['meta_title', 'meta_description'],
            'classes': ['collapse']
        }),
    ]

    def logo_tag(self, obj):
        if obj.logo:
            return format_html('<img src="{}" width="40" height="40" style="border-radius:50%;object-fit:cover;" />', obj.logo.url)
        return '-'
    logo_tag.short_description = 'Logo'

    def banner_preview(self, obj):
        if obj.image:
            return format_html('<img src="{}" width="200" style="border-radius:8px;object-fit:cover;" />', obj.image.url)
        return '-'
    banner_preview.short_description = 'Banner Image'

    def product_count(self, obj):
        count = obj.products.count()
        return format_html('<span class="badge bg-primary">{}</span>', count)
    product_count.short_description = 'Products'


@admin.register(MainCategory)
class MainCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'sort_order', 'is_active', 'subcategory_count']
    list_filter = ['is_active']
    search_fields = ['name']
    prepopulated_fields = {'slug': ('name',)}
    list_editable = ['sort_order', 'is_active']
    list_per_page = 50

    def subcategory_count(self, obj):
        count = obj.subcategories.count()
        return format_html('<span class="badge bg-info">{}</span>', count)
    subcategory_count.short_description = 'Sub Categories'


@admin.register(SubCategory)
class SubCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'main_category', 'slug', 'sort_order', 'is_active', 'product_count']
    list_filter = ['main_category', 'is_active']
    search_fields = ['name', 'main_category__name']
    prepopulated_fields = {'slug': ('name',)}
    list_editable = ['sort_order', 'is_active']
    autocomplete_fields = ['main_category']
    list_per_page = 50

    def product_count(self, obj):
        count = obj.products.count()
        return format_html('<span class="badge bg-primary">{}</span>', count)
    product_count.short_description = 'Products'


@admin.register(Color)
class ColorAdmin(admin.ModelAdmin):
    list_display = ['name', 'color_preview', 'hex_code', 'sort_order', 'variant_count']
    search_fields = ['name']
    list_editable = ['sort_order']
    list_per_page = 50

    def color_preview(self, obj):
        return format_html(
            '<div style="width:28px;height:28px;border-radius:50%;background:{};border:2px solid #ddd;box-shadow:0 2px 4px rgba(0,0,0,0.1);"></div>',
            obj.hex_code
        )
    color_preview.short_description = 'Preview'

    def variant_count(self, obj):
        count = obj.variants.count()
        return format_html('<span class="badge bg-secondary">{}</span>', count)
    variant_count.short_description = 'Variants'


@admin.register(Size)
class SizeAdmin(admin.ModelAdmin):
    list_display = ['name', 'sort_order', 'variant_count']
    search_fields = ['name']
    list_editable = ['sort_order']
    list_per_page = 50

    def variant_count(self, obj):
        count = obj.variants.count()
        return format_html('<span class="badge bg-secondary">{}</span>', count)
    variant_count.short_description = 'Variants'


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'parent', 'slug', 'product_count', 'description']
    search_fields = ['name']
    prepopulated_fields = {'slug': ('name',)}
    list_per_page = 50

    def product_count(self, obj):
        count = Product.objects.filter(category=obj).count()
        return format_html('<span class="badge bg-info">{}</span>', count)
    product_count.short_description = 'Products'


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    inlines = [ProductVariantInline, ProductImageInline]

    list_display = ['sku', 'name', 'brand_display', 'category', 'branch', 'price_range_display', 'total_stock', 'gender', 'image_thumb', 'is_active', 'featured', 'variant_count']
    list_filter = ['is_active', 'featured', 'brand', 'gender', 'color', 'size',
                   ParentCategoryFilter, ChildCategoryFilter, GenderFilter,
                   StockFilter, VariantCountFilter, 'branch']
    search_fields = ['name', 'sku', 'description', 'brand', 'barcode']
    list_editable = ['is_active', 'featured']
    readonly_fields = ['created_at', 'updated_at']
    prepopulated_fields = {'slug': ('name',)}
    autocomplete_fields = ['category', 'brand_ref', 'sub_category', 'branch']
    list_per_page = 50
    date_hierarchy = 'created_at'

    fieldsets = [
        ('Basic Information', {
            'fields': ['name', 'slug', 'sku', 'short_description', 'description', 'brand_ref', 'sub_category', 'branch', 'gender']
        }),
        ('Pricing', {
            'fields': ['price', 'mrp', 'hsn_code']
        }),
        ('SEO', {
            'fields': ['meta_title', 'meta_description', 'meta_keywords', 'og_image'],
            'classes': ['collapse']
        }),
        ('Status', {
            'fields': ['is_active', 'featured', 'created_at', 'updated_at']
        }),
        ('Deprecated Fields (Legacy)', {
            'fields': ['brand', 'category', 'category_type', 'image', 'image_url', 'stock', 'barcode',
                       'gst_sgst', 'gst_cgst', 'gst_igst', 'gst_cess', 'discount', 'color', 'size', 'parent_sku', 'variant_sku'],
            'classes': ['collapse']
        }),
        ('Catalog Import Attributes', {
            'fields': [
                'parent_category_name', 'child_category_name', 'external_variant_id',
                'variant_name', 'size_chart', 'image_url_1', 'image_url_2', 'image_url_3',
                'image_url_4', 'image_url_5', 'image_url_6', 'image_url_7',
                'sole_material', 'marketer_address', 'collection_name',
                'warranty_time_period', 'marketed_by', 'manufacturer_detail',
                'imported_by', 'upper_material', 'size_type', 'product_details',
                'length', 'height', 'breadth', 'dimensions_in_cms',
                'country_origin', 'weight', 'variant_meta_weight',
                'variant_meta_length', 'variant_meta_height', 'variant_meta_breadth',
                'variant_meta_dimensions_in_cms', 'variant_meta_country_origin',
            ],
            'classes': ['collapse'],
        }),
    ]

    actions = ['activate_products', 'deactivate_products', 'feature_products', 'unfeature_products']

    def brand_display(self, obj):
        if obj.brand_ref:
            return format_html('<strong>{}</strong>', obj.brand_ref.name)
        return obj.brand or '-'
    brand_display.short_description = 'Brand'

    def price_range_display(self, obj):
        min_p = obj.min_variant_price
        max_p = obj.max_variant_price
        if min_p != max_p:
            return f'₹{min_p} - ₹{max_p}'
        return f'₹{min_p}'
    price_range_display.short_description = 'Price'

    def total_stock(self, obj):
        stock = obj.total_variant_stock
        if stock <= 5:
            color = 'danger' if stock == 0 else 'warning'
            return format_html('<span class="badge bg-{}">{}</span>', color, stock)
        return format_html('<span class="badge bg-success">{}</span>', stock)
    total_stock.short_description = 'Stock'

    def image_thumb(self, obj):
        url = obj.primary_image
        if url:
            return format_html('<img src="{}" width="50" height="50" style="border-radius:8px;object-fit:cover;" />', url)
        return mark_safe('<span style="color:#999">—</span>')
    image_thumb.short_description = 'Image'

    def variant_count(self, obj):
        count = obj.variants.filter(is_active=True).count()
        if count:
            return format_html('<span class="badge bg-primary">{}</span>', count)
        return '-'
    variant_count.short_description = 'Variants'

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            'variants', 'variant_images'
        ).select_related('category', 'brand_ref', 'sub_category__main_category', 'branch')

    def activate_products(self, request, queryset):
        updated = queryset.update(is_active=True)
        messages.success(request, f'{updated} products activated.')
    activate_products.short_description = 'Activate selected products'

    def deactivate_products(self, request, queryset):
        updated = queryset.update(is_active=False)
        messages.success(request, f'{updated} products deactivated.')
    deactivate_products.short_description = 'Deactivate selected products'

    def feature_products(self, request, queryset):
        updated = queryset.update(featured=True)
        messages.success(request, f'{updated} products featured.')
    feature_products.short_description = 'Feature selected products'

    def unfeature_products(self, request, queryset):
        updated = queryset.update(featured=False)
        messages.success(request, f'{updated} products unfeatured.')
    unfeature_products.short_description = 'Unfeature selected products'

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('import-products/', self.admin_site.admin_view(self.import_view), name='product_import'),
            path('download-sample/', self.admin_site.admin_view(self.download_sample), name='download_sample'),
            path('bulk-image-upload/', self.admin_site.admin_view(self.bulk_image_upload), name='bulk_image_upload'),
        ]
        return custom_urls + urls

    def import_view(self, request):
        if request.method == 'POST':
            form = ProductImportForm(request.POST, request.FILES)
            if form.is_valid():
                file = request.FILES['file']
                update_existing = form.cleaned_data['update_existing']
                ext = os.path.splitext(file.name)[1].lower()
                result = import_products_from_file(file, ext, update_existing)
                messages.success(request, f"Successfully processed {result['created']} created + {result['updated']} updated products.")
                if result['errors']:
                    messages.warning(request, f"{len(result['errors'])} rows had errors:")
                    for err in result['errors'][:20]:
                        messages.error(request, err)
                    if len(result['errors']) > 20:
                        messages.warning(request, f"... and {len(result['errors']) - 20} more errors.")
                return redirect('..')
        else:
            form = ProductImportForm()
        context = {
            'form': form,
            'title': 'Import Products',
            'opts': self.model._meta,
            'has_change_permission': self.has_change_permission(request),
        }
        return render(request, 'admin/product_import.html', context)

    def download_sample(self, request):
        from .sample_excel import generate_dryfruit_sample_excel
        excel_file = generate_dryfruit_sample_excel()
        from django.http import HttpResponse
        response = HttpResponse(
            excel_file.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = 'attachment; filename="owneatmart_sample_catalog.xlsx"'
        return response

    def bulk_image_upload(self, request):
        if request.method == 'POST':
            form = BulkImageUploadForm(request.POST)
            if form.is_valid():
                product = form.cleaned_data['product']
                color = form.cleaned_data['color']
                images = request.FILES.getlist('images')

                uploaded = 0
                for img in images:
                    try:
                        # Validate image
                        PILImage.open(img)
                        img.seek(0)

                        if product:
                            ProductImage.objects.create(
                                product=product,
                                color=color,
                                image=img,
                                is_primary=not ProductImage.objects.filter(product=product, is_primary=True).exists(),
                            )
                        else:
                            # Try to extract product name from filename
                            filename = os.path.splitext(img.name)[0]
                            possible_product = Product.objects.filter(
                                Q(name__icontains=filename) | Q(sku__icontains=filename)
                            ).first()
                            if possible_product:
                                ProductImage.objects.create(
                                    product=possible_product,
                                    color=color,
                                    image=img,
                                    is_primary=not ProductImage.objects.filter(product=possible_product, is_primary=True).exists(),
                                )
                            else:
                                messages.warning(request, f'Could not identify product for: {img.name}')
                                continue
                        uploaded += 1
                    except Exception as e:
                        messages.error(request, f'Error processing {img.name}: {str(e)}')

                if uploaded:
                    messages.success(request, f'Successfully uploaded {uploaded} images.')
                return redirect('..')
        else:
            form = BulkImageUploadForm()
        context = {
            'form': form,
            'title': 'Bulk Image Upload',
            'opts': self.model._meta,
            'has_change_permission': self.has_change_permission(request),
        }
        return render(request, 'admin/bulk_image_upload.html', context)


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = ['sku', 'product', 'color', 'size', 'price', 'mrp', 'hsn_code', 'stock', 'stock_status', 'image_tag', 'is_active']
    list_filter = ['is_active', 'color', 'size', VariantStockFilter, 'product__brand']
    search_fields = ['sku', 'product__name', 'barcode']
    list_editable = ['price', 'mrp', 'stock', 'is_active']
    autocomplete_fields = ['product', 'color', 'size']
    list_per_page = 50

    def stock_status(self, obj):
        if obj.stock == 0:
            return mark_safe('<span class="badge bg-danger">Out</span>')
        if obj.stock <= 5:
            return format_html('<span class="badge bg-warning text-dark">Low ({})</span>', obj.stock)
        return mark_safe('<span class="badge bg-success">In Stock</span>')
    stock_status.short_description = 'Status'

    def image_tag(self, obj):
        if obj.image:
            return format_html('<img src="{}" width="50" height="50" style="object-fit:cover;border-radius:4px;" />', obj.image.url)
        return '-'
    image_tag.short_description = 'Image'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('product', 'color', 'size')


@admin.register(ProductImage)
class ProductImageAdmin(admin.ModelAdmin):
    list_display = ['thumbnail', 'product', 'color', 'variant_sku', 'is_primary', 'sort_order']
    list_filter = ['is_primary', 'color']
    search_fields = ['product__name', 'product__sku']
    autocomplete_fields = ['product', 'variant', 'color']
    list_editable = ['is_primary', 'sort_order']
    list_per_page = 50

    def thumbnail(self, obj):
        if obj.image:
            return format_html('<img src="{}" width="80" height="80" style="object-fit:cover;border-radius:6px;box-shadow:0 2px 4px rgba(0,0,0,0.1);" />', obj.image.url)
        return '-'
    thumbnail.short_description = 'Image'

    def variant_sku(self, obj):
        return obj.variant.sku if obj.variant else '-'
    variant_sku.short_description = 'Variant SKU'


class TrackingHistoryInline(admin.TabularInline):
    model = TrackingHistory
    extra = 0
    readonly_fields = ['status', 'location', 'remarks', 'created_at']
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class ShipmentInline(admin.TabularInline):
    model = Shipment
    extra = 0
    readonly_fields = ['shipment_id', 'awb_code', 'courier_name', 'tracking_number', 'status', 'created_at']
    can_delete = False


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = ['image_preview', 'product', 'variant', 'quantity', 'price', 'mrp', 'sku', 'size', 'color']
    readonly_fields = ['image_preview']
    autocomplete_fields = ['product', 'variant']

    def image_preview(self, obj):
        image_url = obj.product.primary_image if obj and obj.product_id else ''
        if image_url:
            return format_html(
                '<img src="{}" width="60" height="60" style="object-fit:cover;border-radius:4px;" />',
                image_url,
            )
        return '-'
    image_preview.short_description = 'Product Image'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('product', 'variant')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    inlines = [OrderItemInline, TrackingHistoryInline, ShipmentInline]

    list_display = ['order_number', 'items_preview', 'user', 'total_amount', 'status', 'status_badge', 'payment_status', 'assigned_store_info', 'is_backorder_badge', 'shipping_status_display', 'refund_status', 'awb_code', 'item_count', 'created_at']
    list_filter = ['status', 'payment_status', 'is_backorder', 'assigned_store', 'shipping_status', 'refund_status', 'created_at']
    search_fields = ['order_number', 'user__username', 'user__email', 'awb_code', 'courier_name', 'assigned_store__manager_name', 'refund_reference']
    readonly_fields = ['created_at', 'updated_at', 'order_number', 'allocated_at', 'shiprocket_order_id', 'shipment_id', 'awb_code', 'courier_name', 'tracking_number', 'tracking_url', 'shipping_status', 'pickup_status', 'label_url', 'invoice_url']
    list_per_page = 50
    date_hierarchy = 'created_at'
    list_editable = ['status']
    autocomplete_fields = ['assigned_store', 'reassigned_from']

    fieldsets = [
        ('Order Info', {
            'fields': ['order_number', 'user', 'total_amount', 'status', 'payment_status', 'payment_method', 'is_backorder']
        }),
        ('Customer Details', {
            'fields': ['customer_name', 'customer_mobile', 'customer_latitude', 'customer_longitude'],
            'classes': ['collapse']
        }),
        ('Shipping Address', {
            'fields': ['shipping_address', 'shipping_city', 'shipping_state', 'shipping_zipcode', 'shipping_country']
        }),
        ('Store Allocation', {
            'fields': ['assigned_store', 'reassigned_from', 'allocated_at']
        }),
        ('Cashfree Payment', {
            'fields': ['cashfree_order_id', 'cashfree_reference_id', 'cashfree_payment_status'],
            'classes': ['collapse']
        }),
        ('Shiprocket', {
            'fields': ['shiprocket_order_id', 'shipment_id', 'awb_code', 'courier_name', 'courier_id', 'estimated_shipping_cost', 'tracking_number', 'tracking_url', 'shipping_status', 'pickup_status', 'label_url', 'invoice_url', 'shiprocket_response'],
            'classes': ['collapse']
        }),
        ('Cancellation & Refund', {
            'fields': ['cancelled_at', 'cancellation_reason', 'refund_status', 'refund_amount', 'refund_reference', 'refund_initiated_at'],
            'classes': ['collapse']
        }),
    ]

    def status_badge(self, obj):
        colors = {
            'pending': 'secondary', 'allocated': 'primary', 'packed': 'info',
            'shipped': 'warning', 'out_for_delivery': 'info', 'delivered': 'success',
            'cancelled': 'danger', 'returned': 'dark',
        }
        color = colors.get(obj.status, 'secondary')
        return format_html('<span class="badge bg-{}">{}</span>', color, obj.get_status_display())
    status_badge.short_description = 'Status'

    def assigned_store_info(self, obj):
        if obj.assigned_store:
            return format_html(
                '<a href="{}">{}</a>',
                reverse('admin:store_store_change', args=[obj.assigned_store.id]),
                obj.assigned_store.store_id
            )
        return '-'
    assigned_store_info.short_description = 'Store'

    def is_backorder_badge(self, obj):
        if obj.is_backorder:
            return mark_safe('<span class="badge bg-danger">Backorder</span>')
        return '-'
    is_backorder_badge.short_description = 'Backorder'

    def item_count(self, obj):
        count = obj.items.count()
        return format_html('<span class="badge bg-secondary">{}</span>', count)
    item_count.short_description = 'Items'

    def items_preview(self, obj):
        rows = []
        for item in obj.items.all():
            image_url = item.product.primary_image
            image = (
                format_html(
                    '<img src="{}" width="40" height="40" style="object-fit:cover;border-radius:4px;" />',
                    image_url,
                )
                if image_url else ''
            )
            size = item.variant.size if item.variant and item.variant.size else item.size
            color = item.variant.color if item.variant and item.variant.color else item.color
            details = ' · '.join(
                value for value in (
                    f'Size: {size}' if size else '',
                    str(color) if color else '',
                    f'Qty: {item.quantity}',
                ) if value
            )
            rows.append((format_html(
                '<div style="display:flex;align-items:center;gap:8px;margin:3px 0;">'
                '{}<span>{}<br><small>{}</small></span></div>',
                image,
                item.product.name,
                details,
            ),))
        return format_html_join('', '{}', rows) or '-'
    items_preview.short_description = 'Products'

    def shipping_status_display(self, obj):
        if not obj.shipping_status:
            return '-'
        colors = {'shipment_created': 'info', 'picked_up': 'warning', 'in_transit': 'primary', 'out_for_delivery': 'info', 'delivered': 'success', 'rto': 'danger', 'cancelled': 'danger'}
        color = colors.get(obj.shipping_status, 'secondary')
        return format_html('<span class="badge bg-{}">{}</span>', color, obj.shipping_status.replace('_', ' ').title())
    shipping_status_display.short_description = 'Shipping'

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            Prefetch(
                'items',
                queryset=OrderItem.objects.select_related(
                    'product', 'variant__color', 'variant__size'
                ),
            ),
        ).select_related('assigned_store')

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('allocate-order/', self.admin_site.admin_view(self.allocate_order_view), name='allocate_order'),
        ]
        return custom_urls + urls

    def allocate_order_view(self, request):
        from django.shortcuts import render
        from .allocation import allocate_order_to_store, get_store_fulfillment

        if request.method == 'POST':
            order_id = request.POST.get('order_id')
            store_id = request.POST.get('store_id')
            if order_id:
                order = get_object_or_404(Order, id=order_id)
                store = get_object_or_404(Store, id=store_id) if store_id else None
                fallback_used = False
                try:
                    if store is not None and not get_store_fulfillment(order, store)['can_fulfill']:
                        # The selected store cannot supply every item, so let
                        # the allocation rules pick the best store that can.
                        store_obj, can_fulfill = allocate_order_to_store(order)
                        fallback_used = True
                    else:
                        store_obj, can_fulfill = allocate_order_to_store(order, store)
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return redirect('..')
                if store_obj:
                    if fallback_used and store is not None and store_obj.pk != store.pk:
                        messages.success(
                            request,
                            f'{store.manager_name} does not have enough stock; '
                            f'order #{order.order_number} was auto-allocated to '
                            f'{store_obj.manager_name}.'
                        )
                    else:
                        messages.success(request, f'Order #{order.order_number} allocated to {store_obj.manager_name}')
                else:
                    messages.warning(request, f'Order #{order.order_number} marked as backorder (no store)')
                return redirect('..')

        pending_orders = Order.objects.filter(status='pending', assigned_store__isnull=True).select_related('user')
        stores = Store.objects.filter(is_active=True)
        return render(request, 'admin/allocate_order.html', {
            'pending_orders': pending_orders,
            'stores': stores,
            'title': 'Manual Order Allocation',
        })


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ['order', 'product', 'variant_info', 'quantity', 'price', 'total']
    list_filter = ['order__status']
    search_fields = ['order__order_number', 'product__name']

    def variant_info(self, obj):
        if obj.variant:
            parts = []
            if obj.variant.color:
                parts.append(str(obj.variant.color))
            if obj.variant.size:
                parts.append(str(obj.variant.size))
            return ' / '.join(parts) if parts else '-'
        return '-'
    variant_info.short_description = 'Variant'

    def total(self, obj):
        return f'₹{obj.price * obj.quantity}'
    total.short_description = 'Total'


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ['product', 'user', 'rating', 'rating_stars', 'created_at']
    list_filter = ['rating', 'created_at']
    search_fields = ['product__name', 'user__username', 'comment']
    list_per_page = 50

    def rating_stars(self, obj):
        stars = '★' * obj.rating + '☆' * (5 - obj.rating)
        return format_html('<span style="color:#f39c12;">{}</span>', stars)
    rating_stars.short_description = 'Stars'


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ['name', 'email', 'subject', 'is_resolved', 'created_at']
    list_filter = ['is_resolved', 'created_at']
    search_fields = ['name', 'email', 'subject']
    list_editable = ['is_resolved']
    list_per_page = 50


@admin.register(Wishlist)
class WishlistAdmin(admin.ModelAdmin):
    list_display = ['user', 'product', 'added_date']
    list_filter = ['added_date']
    search_fields = ['user__username', 'product__name']
    list_per_page = 50


admin.site.register(Cart)


# ── Brand Size Charts ─────────────────────────────────────────────────────────

@admin.register(BrandSizeChart)
class BrandSizeChartAdmin(admin.ModelAdmin):
    list_display = ['brand', 'gender', 'image_preview', 'is_active']
    list_filter = ['brand', 'gender', 'is_active']
    search_fields = ['brand__name']
    list_editable = ['is_active']

    def image_preview(self, obj):
        url = obj.chart_url()
        if url:
            return format_html('<img src="{}" style="max-height:40px;max-width:60px;">', url)
        return '-'
    image_preview.short_description = 'Preview'


# ── StoreInventory, Shipment, TrackingHistory ─────────────────────────

@admin.register(StoreInventory)
class StoreInventoryAdmin(admin.ModelAdmin):
    list_display = ['store', 'variant', 'sku', 'color', 'size', 'quantity', 'updated_at']
    list_filter = ['store', 'color', 'size']
    search_fields = ['sku', 'variant__sku', 'variant__product__name']
    list_editable = ['quantity']
    autocomplete_fields = ['store', 'variant', 'color', 'size']
    list_per_page = 50

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('store', 'variant__product', 'color', 'size')


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display = ['manager_name', 'store_id', 'store_code', 'city', 'state', 'phone', 'is_active', 'order_count']
    list_filter = ['is_active', 'city', 'state']
    search_fields = ['manager_name', 'store_id', 'store_code', 'city', 'phone']
    list_editable = ['is_active']
    fieldsets = [
        ('Basic Information', {
            'fields': ['manager_name', 'email', 'phone', 'contact_number', 'store_id', 'store_code', 'is_active']
        }),
        ('Shiprocket Pickup', {
            'fields': ['shiprocket_pickup_location'],
        }),
        ('Address', {
            'fields': ['address', 'city', 'state', 'pincode']
        }),
        ('Location (for allocation)', {
            'fields': ['latitude', 'longitude'],
            'classes': ['collapse']
        }),
        ('User Account', {
            'fields': ['user'],
            'classes': ['collapse']
        }),
    ]

    def order_count(self, obj):
        count = obj.orders.count()
        return format_html('<span class="badge bg-primary">{}</span>', count)
    order_count.short_description = 'Orders'

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(order_cnt=Count('orders'))


@admin.register(UserStoreAccess)
class UserStoreAccessAdmin(admin.ModelAdmin):
    list_display = ['user', 'store', 'role', 'is_active', 'updated_at']
    list_filter = ['role', 'is_active', 'store']
    search_fields = ['user__username', 'user__email', 'store__manager_name', 'store__store_id', 'store__store_code']
    autocomplete_fields = ['user', 'store']
    list_editable = ['role', 'is_active']


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ['order', 'awb_code', 'courier_name', 'tracking_number', 'status', 'created_at']
    list_filter = ['status', 'courier_name']
    search_fields = ['awb_code', 'tracking_number', 'order__order_number']
    list_per_page = 50

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('order')


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ['name', 'location', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'location']
    list_editable = ['is_active']
    list_per_page = 50


@admin.register(TrackingHistory)
class TrackingHistoryAdmin(admin.ModelAdmin):
    list_display = ['order', 'status', 'location', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['order__order_number', 'status']
    list_per_page = 50

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('order')


@admin.register(GSTHSNRate)
class GSTHSNRateAdmin(admin.ModelAdmin):
    list_display = ['hsn_code', 'description', 'gst_rate', 'effective_from', 'effective_to', 'is_active']
    list_filter = ['is_active', 'gst_rate']
    search_fields = ['hsn_code', 'description']
    ordering = ['hsn_code', '-effective_from']


@admin.register(SellerGSTRegistration)
class SellerGSTRegistrationAdmin(admin.ModelAdmin):
    list_display = ['legal_name', 'gstin', 'store', 'state', 'state_code', 'is_default', 'is_active']
    list_filter = ['is_active', 'is_default', 'state_code']
    search_fields = ['legal_name', 'gstin', 'state', 'store__store_id']
    autocomplete_fields = ['store']


@admin.register(GSTInvoice)
class GSTInvoiceAdmin(admin.ModelAdmin):
    change_list_template = 'admin/store/gst_invoice_change_list.html'
    list_display = [
        'invoice_number', 'invoice_date', 'order', 'seller_gstin',
        'place_of_supply_state', 'taxable_amount', 'total_gst', 'total_amount',
    ]
    list_filter = ['invoice_date', 'seller_state_code', 'place_of_supply_state_code']
    search_fields = ['invoice_number', 'order__order_number', 'seller_gstin', 'customer_gstin']
    readonly_fields = [
        field.name for field in GSTInvoice._meta.fields
    ]
    actions = ['issue_credit_notes_for_cancelled_or_returned_orders']
    date_hierarchy = 'invoice_date'

    def get_urls(self):
        custom_urls = [
            path(
                'gst-summary/',
                self.admin_site.admin_view(self.gst_summary_view),
                name='store_gst_summary',
            ),
        ]
        return custom_urls + super().get_urls()

    def gst_summary_view(self, request):
        from .services.gst import gst_summary_report

        summary = gst_summary_report(
            request.GET.get('start_date') or None,
            request.GET.get('end_date') or None,
        )
        return render(request, 'admin/store/gst_summary_report.html', {
            **self.admin_site.each_context(request),
            'title': 'GST Summary Report',
            'summary': summary,
            'start_date': request.GET.get('start_date', ''),
            'end_date': request.GET.get('end_date', ''),
            'opts': self.model._meta,
        })

    @admin.action(description='Issue credit notes for cancelled/returned orders')
    def issue_credit_notes_for_cancelled_or_returned_orders(self, request, queryset):
        from .services.gst import create_credit_note

        created = 0
        for invoice in queryset.select_related('order').prefetch_related('lines'):
            if invoice.order.status not in ('cancelled', 'returned'):
                self.message_user(
                    request,
                    f'{invoice.invoice_number} was skipped: order is not cancelled or returned.',
                    level=messages.WARNING,
                )
                continue
            quantities = {}
            for line in invoice.lines.all():
                already_returned = line.credit_note_lines.aggregate(
                    total=Sum('quantity')
                )['total'] or 0
                remaining = line.quantity - already_returned
                if remaining:
                    quantities[line.order_item_id] = remaining
            if not quantities:
                continue
            try:
                create_credit_note(
                    invoice,
                    quantities,
                    f'Order {invoice.order.status}',
                )
                created += 1
            except (ValueError, ValidationError) as exc:
                self.message_user(
                    request,
                    f'{invoice.invoice_number}: {exc}',
                    level=messages.ERROR,
                )
        if created:
            self.message_user(request, f'Created {created} GST credit note(s).')


@admin.register(GSTInvoiceLine)
class GSTInvoiceLineAdmin(admin.ModelAdmin):
    list_display = [
        'invoice', 'brand', 'product_name', 'sku', 'hsn_code', 'quantity',
        'gst_rate', 'taxable_value', 'cgst_amount', 'sgst_amount',
        'igst_amount', 'line_total',
    ]
    list_filter = ['gst_rate', 'hsn_code', 'brand', 'invoice__place_of_supply_state_code']
    search_fields = ['invoice__invoice_number', 'sku', 'product_name', 'hsn_code', 'brand']
    readonly_fields = [field.name for field in GSTInvoiceLine._meta.fields]


@admin.register(GSTCreditNote)
class GSTCreditNoteAdmin(admin.ModelAdmin):
    list_display = [
        'credit_note_number', 'invoice', 'issue_date', 'reason',
        'taxable_amount', 'total_gst', 'total_amount',
    ]
    list_filter = ['issue_date']
    search_fields = ['credit_note_number', 'invoice__invoice_number', 'reason']
    readonly_fields = [field.name for field in GSTCreditNote._meta.fields]


@admin.register(GSTCreditNoteLine)
class GSTCreditNoteLineAdmin(admin.ModelAdmin):
    list_display = [
        'credit_note', 'invoice_line', 'quantity', 'taxable_value',
        'cgst_amount', 'sgst_amount', 'igst_amount', 'total_amount',
    ]
    readonly_fields = [field.name for field in GSTCreditNoteLine._meta.fields]


@admin.register(HomeBanner)
class HomeBannerAdmin(admin.ModelAdmin):
    """Manage homepage hero slider images (add / edit / delete / reorder)."""
    list_display = ('title', 'image_preview', 'is_active', 'sort_order', 'created_at')
    list_editable = ('is_active', 'sort_order')
    list_filter = ('is_active',)
    search_fields = ('title', 'subtitle')
    readonly_fields = ('image_preview', 'created_at')

    def image_preview(self, obj):
        if obj.image:
            return format_html(
                '<img src="{}" alt="" style="height:50px;width:auto;object-fit:cover;border-radius:4px;">',
                obj.image.url,
            )
        return 'No image'

    image_preview.short_description = 'Image'


# ─── Smart Returns & Reverse Pickup (audit) ──────────────────────────────────

class ReturnItemInline(admin.TabularInline):
    model = ReturnItem
    extra = 0
    readonly_fields = ('order_item', 'quantity', 'reason')


class ReturnPartnerRateInline(admin.TabularInline):
    model = ReturnPartnerRate
    extra = 0
    readonly_fields = (
        'provider', 'provider_name', 'courier_id', 'courier_name',
        'actual_charge', 'platform_charge', 'customer_charge', 'estimated_days',
        'quoted_at',
    )


class ReturnStatusHistoryInline(admin.TabularInline):
    model = ReturnStatusHistory
    extra = 0
    readonly_fields = ('status', 'note', 'changed_by', 'created_at')


@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = (
        'return_id', 'order', 'user', 'status', 'payment_status',
        'selected_provider_name', 'customer_charge', 'reverse_awb',
        'refund_status', 'created_at',
    )
    list_filter = ('status', 'payment_status', 'selected_provider', 'refund_status')
    search_fields = ('return_id', 'order__order_number', 'user__email', 'reverse_awb',
                     'payment_transaction_id')
    readonly_fields = ('return_id', 'created_at', 'updated_at')
    inlines = (ReturnItemInline, ReturnPartnerRateInline, ReturnStatusHistoryInline)
    fieldsets = (
        ('Return', {
            'fields': ('return_id', 'order', 'user', 'status', 'reason', 'reason_details'),
        }),
        ('Pickup', {
            'fields': ('pickup_name', 'pickup_address', 'pickup_city', 'pickup_state',
                       'pickup_pincode', 'pickup_phone'),
        }),
        ('Rates & Payment', {
            'fields': ('selected_provider', 'selected_provider_name', 'selected_courier_id',
                       'actual_shipping_cost', 'platform_charge', 'customer_charge',
                       'payment_status', 'payment_transaction_id', 'cashfree_order_id',
                       'cashfree_reference_id', 'payment_attempts'),
        }),
        ('Logistics', {
            'fields': ('reverse_awb', 'shiprocket_order_id', 'shipment_id', 'courier_name',
                       'tracking_url', 'tracking_status', 'pickup_status', 'booked_at',
                       'booking_error', 'last_tracking_sync'),
        }),
        ('Quality check & refund', {
            'fields': ('qc_notes', 'rejection_reason', 'refund_amount', 'refund_status',
                       'refund_reference', 'refund_initiated_at', 'completed_at'),
        }),
        ('Audit', {
            'fields': ('rates_snapshot', 'gateway_response', 'logistics_response',
                       'created_at', 'updated_at'),
        }),
    )


@admin.register(ReturnPaymentTransaction)
class ReturnPaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ('gateway_order_id', 'return_request', 'amount', 'status',
                    'reference_id', 'created_at')
    list_filter = ('status', 'gateway')
    search_fields = ('gateway_order_id', 'reference_id', 'return_request__return_id')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(ReturnStatusHistory)
class ReturnStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ('return_request', 'status', 'changed_by', 'created_at')
    list_filter = ('status',)
    search_fields = ('return_request__return_id',)
    readonly_fields = ('created_at',)
