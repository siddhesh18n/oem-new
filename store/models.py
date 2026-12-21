from django.db import models
from django.contrib.auth.models import User
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.utils.text import slugify
from django.utils import timezone
from datetime import date, timedelta
import time
import re
import random
import uuid
from decimal import Decimal

# API Key Management models live in their own module to keep this legacy file
# manageable; importing here registers them with the ``store`` app.
from .api_key_models import (  # noqa: F401
    APIKeyConfig, APIKeyAuditLog, PROVIDER_CHOICES, ENVIRONMENT_CHOICES,
    SECRET_FIELDS, PROVIDER_ENV_DEFAULTS, PROVIDER_DEFAULT_URLS,
)
# Integrations Management models live in their own module for the same reason.
from .integration_models import (  # noqa: F401
    Integration, IntegrationConfiguration, IntegrationConnectionLog,
    CATEGORY_CHOICES, INTEGRATION_STATUS_CHOICES, CONNECTION_STATUS_CHOICES,
)


GENDER_CHOICES = [
    ('men', 'Men'),
    ('women', 'Women'),
    ('kids', 'Kids'),
    ('unisex', 'Unisex'),
]


def get_product_price_details(product, variant=None):
    """Return the list price and payable unit price for a product or variant."""
    price = variant.price if variant else product.price
    mrp = variant.mrp if variant else product.mrp
    price = price or Decimal('0.00')
    mrp = mrp or Decimal('0.00')

    if mrp > price:
        return mrp, price

    mrp = max(mrp, price)
    discount = max(product.discount or Decimal('0.00'), Decimal('0.00'))
    return mrp, max(price - discount, Decimal('0.00'))


def generate_unique_slug(model_class, base_slug, max_length=255):
    slug = slugify(base_slug)[:max_length]
    if not slug:
        slug = f'product-{int(time.time())}'
    original_slug = slug
    counter = 1
    while model_class.objects.filter(slug=slug).exists():
        suffix = f'-{counter}'
        slug = f'{original_slug[:max_length - len(suffix)]}{suffix}'
        counter += 1
    return slug


class Brand(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    logo = models.ImageField(upload_to='brands/', blank=True, null=True)
    image = models.ImageField(upload_to='brands/banners/', blank=True, null=True, help_text='Large brand banner image for homepage cards')
    description = models.TextField(blank=True, default='')
    meta_title = models.CharField(max_length=255, blank=True, default='')
    meta_description = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['slug']),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        if not self.meta_title and self.name:
            self.meta_title = self.name
        if not self.meta_description and self.description:
            self.meta_description = self.description[:200]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class BrandSizeChart(models.Model):
    brand = models.ForeignKey(Brand, on_delete=models.CASCADE, related_name='size_charts')
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, blank=True, default='')
    image = models.ImageField(upload_to='size_charts/', blank=True, null=True)
    image_url = models.URLField(blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Brand size charts"
        unique_together = ('brand', 'gender')
        indexes = [
            models.Index(fields=['brand', 'gender']),
        ]

    def __str__(self):
        return f"{self.brand.name} - {self.gender or 'All'} Size Chart"

    def chart_url(self):
        if self.image:
            return self.image.url
        return self.image_url


class Color(models.Model):
    name = models.CharField(max_length=100, unique=True)
    hex_code = models.CharField(max_length=7, default='#000000', help_text='Hex color code e.g. #FF0000')
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class Size(models.Model):
    name = models.CharField(max_length=50, unique=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['sort_order']

    def __str__(self):
        return self.name


class MainCategory(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to='main_categories/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    meta_title = models.CharField(max_length=255, blank=True, default='')
    meta_description = models.TextField(blank=True, default='')
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Main Categories"
        ordering = ['sort_order', 'name']
        indexes = [
            models.Index(fields=['slug']),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        if not self.meta_title and self.name:
            self.meta_title = self.name
        if not self.meta_description and self.description:
            self.meta_description = self.description[:200]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class SubCategory(models.Model):
    main_category = models.ForeignKey(MainCategory, on_delete=models.CASCADE, related_name='subcategories')
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to='sub_categories/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    meta_title = models.CharField(max_length=255, blank=True, default='')
    meta_description = models.TextField(blank=True, default='')
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Sub Categories"
        ordering = ['main_category', 'sort_order', 'name']
        unique_together = ('main_category', 'name')
        indexes = [
            models.Index(fields=['slug']),
            models.Index(fields=['main_category']),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)
            self.slug = generate_unique_slug(SubCategory, base, 100)
        if not self.meta_title and self.name:
            self.meta_title = self.name
        if not self.meta_description and self.description:
            self.meta_description = self.description[:200]
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.main_category.name} / {self.name}"


class Category(models.Model):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children')
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to='categories/', blank=True, null=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)

    class Meta:
        verbose_name_plural = "Categories"
        indexes = [
            models.Index(fields=['slug']),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)
            self.slug = generate_unique_slug(Category, base, 100)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Product(models.Model):
    FOOTWEAR = 'footwear'
    APPAREL = 'apparel'
    ACCESSORIES = 'accessories'
    CATEGORY_TYPE_CHOICES = [
        (FOOTWEAR, 'Footwear'),
        (APPAREL, 'Apparel'),
        (ACCESSORIES, 'Accessories'),
    ]

    name = models.CharField(max_length=1000)
    slug = models.SlugField(max_length=255, blank=True, db_index=True)
    sku = models.CharField(max_length=200, null=True, blank=True, db_index=True)
    short_description = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, default='')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    mrp = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    brand_ref = models.ForeignKey(Brand, on_delete=models.SET_NULL, null=True, blank=True, related_name='products')
    sub_category = models.ForeignKey(SubCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name='products')
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, blank=True, default='')
    extra_data = models.JSONField(blank=True, default=dict)
    article = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('delisted', 'Delisted'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, blank=True, default='active')
    featured = models.BooleanField(default=False)
    meta_title = models.CharField(max_length=255, blank=True, default='')
    meta_description = models.TextField(blank=True, default='')
    meta_keywords = models.CharField(max_length=255, blank=True, default='')
    og_image = models.ImageField(upload_to='og_images/', blank=True, null=True)
    size_chart = models.URLField(blank=True, default='', help_text='URL to size chart image')
    branch = models.ForeignKey('Branch', on_delete=models.SET_NULL, null=True, blank=True, related_name='products')

    # ── Deprecated fields (kept for backward compatibility, removed in Phase 2) ──
    parent_sku = models.CharField(max_length=100, blank=True, default='', db_index=True)
    variant_sku = models.CharField(max_length=200, blank=True, default='')
    brand = models.CharField(max_length=200, blank=True, default='')
    category = models.ForeignKey(Category, on_delete=models.CASCADE, null=True, blank=True)
    category_type = models.CharField(max_length=20, choices=CATEGORY_TYPE_CHOICES, blank=True, default='')
    image = models.ImageField(upload_to='products/', blank=True, null=True)
    image_url = models.TextField(blank=True, default='')
    stock = models.IntegerField(default=0)
    barcode = models.CharField(max_length=200, blank=True, default='')
    hsn_code = models.CharField(max_length=200, blank=True, default='')
    gst_sgst = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst_cgst = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst_igst = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst_cess = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    color = models.CharField(max_length=200, blank=True, default='')
    size = models.CharField(max_length=200, blank=True, default='')
    parent_category_name = models.CharField(max_length=200, blank=True, default='')
    child_category_name = models.CharField(max_length=200, blank=True, default='')
    external_variant_id = models.CharField(max_length=200, blank=True, default='')
    variant_name = models.CharField(max_length=200, blank=True, default='')
    image_url_1 = models.URLField(max_length=500, blank=True, default='')
    image_url_2 = models.URLField(max_length=500, blank=True, default='')
    image_url_3 = models.URLField(max_length=500, blank=True, default='')
    image_url_4 = models.URLField(max_length=500, blank=True, default='')
    image_url_5 = models.URLField(max_length=500, blank=True, default='')
    image_url_6 = models.URLField(max_length=500, blank=True, default='')
    image_url_7 = models.URLField(max_length=500, blank=True, default='')
    sole_material = models.CharField(max_length=200, blank=True, default='')
    marketer_address = models.CharField(max_length=200, blank=True, default='')
    collection_name = models.CharField(max_length=200, blank=True, default='')
    warranty_time_period = models.CharField(max_length=200, blank=True, default='')
    marketed_by = models.CharField(max_length=200, blank=True, default='')
    manufacturer_detail = models.CharField(max_length=200, blank=True, default='')
    imported_by = models.CharField(max_length=200, blank=True, default='')
    upper_material = models.CharField(max_length=200, blank=True, default='')
    size_type = models.CharField(max_length=200, blank=True, default='')
    product_details = models.TextField(blank=True, default='')
    length = models.CharField(max_length=200, blank=True, default='')
    height = models.CharField(max_length=200, blank=True, default='')
    breadth = models.CharField(max_length=200, blank=True, default='')
    dimensions_in_cms = models.CharField(max_length=200, blank=True, default='')
    country_origin = models.CharField(max_length=200, blank=True, default='')
    weight = models.CharField(max_length=200, blank=True, default='')
    # Parcel metadata defaults (grams / cm) used when a catalog import omits values.
    # Dimensions describe one watch box and keep volumetric weight <= dead weight.
    variant_meta_weight = models.CharField(max_length=200, blank=True, default='500')
    variant_meta_length = models.CharField(max_length=200, blank=True, default='20')
    variant_meta_height = models.CharField(max_length=200, blank=True, default='8')
    variant_meta_breadth = models.CharField(max_length=200, blank=True, default='15')
    variant_meta_dimensions_in_cms = models.CharField(max_length=200, blank=True, default='')
    variant_meta_country_origin = models.CharField(max_length=200, blank=True, default='')

    class Meta:
        indexes = [
            models.Index(fields=['slug']),
            models.Index(fields=['brand']),
            models.Index(fields=['category']),
            models.Index(fields=['sub_category']),
            models.Index(fields=['is_active', 'featured']),
            models.Index(fields=['gender']),
            models.Index(fields=['sku']),
            models.Index(fields=['barcode']),
            models.Index(fields=['branch']),
        ]

    def save(self, *args, **kwargs):
        if not self.slug and self.name:
            base = slugify(self.name)
            self.slug = generate_unique_slug(Product, base, 255)
        if not self.meta_title and self.name:
            self.meta_title = self.name
        if not self.meta_description and self.description:
            clean_desc = re.sub(r'<[^>]+>', '', self.description)
            self.meta_description = clean_desc[:200]
        if not self.meta_keywords and self.name:
            self.meta_keywords = ', '.join(re.sub(r'[^\w\s]', '', self.name).split()[:10])
        if self.mrp and self.price:
            if self.mrp > self.price:
                self.discount = self.mrp - self.price
        super().save(*args, **kwargs)

    @property
    def primary_image(self):
        all_images = list(self.variant_images.all())
        for product_image in all_images:
            if product_image.is_primary:
                if product_image.image:
                    return product_image.image.url
                if product_image.image_url:
                    return product_image.image_url
        for product_image in all_images:
            if product_image.image:
                return product_image.image.url
            if product_image.image_url:
                return product_image.image_url

        for variant in self.variants.all():
            if variant.is_active and variant.image:
                return variant.image.url
        if self.image:
            return self.image.url
        for index in range(1, 8):
            image_url = getattr(self, f'image_url_{index}', '').strip()
            if image_url:
                return image_url
        if self.image_url:
            for url in self.image_url.split('|'):
                if url.strip():
                    return url.strip()
        return ''

    @property
    def all_images(self):
        images = []
        seen = set()
        for vi in self.variant_images.all():
            url = vi.image.url if vi.image else (vi.image_url or '')
            url = url.strip()
            if url and url not in seen:
                seen.add(url)
                images.append(url)
        for v in self.variants.all():
            if v.image:
                url = v.image.url.strip()
                if url and url not in seen:
                    seen.add(url)
                    images.append(url)
        if self.image:
            url = self.image.url.strip()
            if url and url not in seen:
                seen.add(url)
                images.append(url)
        for index in range(1, 8):
            url = getattr(self, f'image_url_{index}', '').strip()
            if url and url not in seen:
                seen.add(url)
                images.append(url)
        if self.image_url:
            urls = [u.strip() for u in self.image_url.split('|') if u.strip()]
            for url in urls:
                if url not in seen:
                    seen.add(url)
                    images.append(url)
        return images if images else []

    @property
    def discount_percent(self):
        if self.mrp and self.mrp > 0:
            return int(((self.mrp - self.price) / self.mrp) * 100)
        return 0

    @property
    def min_variant_price(self):
        min_price = self.variants.filter(is_active=True).aggregate(models.Min('price'))['price__min']
        return min_price if min_price else self.price

    @property
    def max_variant_price(self):
        max_price = self.variants.filter(is_active=True).aggregate(models.Max('price'))['price__max']
        return max_price if max_price else self.price

    @property
    def total_variant_stock(self):
        result = self.variants.filter(is_active=True).aggregate(models.Sum('stock'))['stock__sum']
        return result if result else self.stock

    @property
    def available_colors(self):
        return Color.objects.filter(variants__product=self, variants__is_active=True).distinct().order_by('sort_order')

    @property
    def available_sizes(self):
        return Size.objects.filter(variants__product=self, variants__is_active=True).distinct().order_by('sort_order')

    def get_available_sizes(self, color=None):
        qs = self.variants.filter(is_active=True)
        if color:
            qs = qs.filter(color=color)
        return Size.objects.filter(variants__in=qs).distinct().order_by('sort_order')

    def get_available_colors(self):
        return Color.objects.filter(variants__product=self, variants__is_active=True).distinct()

    def get_variants_by_color(self, color_id):
        return self.variants.filter(is_active=True, color_id=color_id).select_related('size')

    def __str__(self):
        return self.name


class ProductVariant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='variants')
    color = models.ForeignKey(Color, on_delete=models.SET_NULL, null=True, blank=True, related_name='variants')
    size = models.ForeignKey(Size, on_delete=models.SET_NULL, null=True, blank=True, related_name='variants')
    sku = models.CharField(max_length=200, db_index=True)
    hsn_code = models.CharField(max_length=8, blank=True, default='')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    mrp = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    stock = models.IntegerField(default=0)
    barcode = models.CharField(max_length=200, blank=True, default='')
    image = models.ImageField(upload_to='variants/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['product', 'color', 'size']
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['product', 'color', 'size']),
            models.Index(fields=['barcode']),
        ]

    @property
    def primary_image(self):
        if self.image:
            return self.image.url
        primary_vi = self.images.filter(is_primary=True).first()
        if primary_vi:
            if primary_vi.image:
                return primary_vi.image.url
            if primary_vi.image_url:
                return primary_vi.image_url
        first_vi = self.images.first()
        if first_vi:
            if first_vi.image:
                return first_vi.image.url
            if first_vi.image_url:
                return first_vi.image_url
        return self.product.primary_image

    @property
    def all_images(self):
        images = []
        seen = set()
        for vi in self.images.all():
            url = vi.image.url if vi.image else (vi.image_url or '')
            url = url.strip()
            if url and url not in seen:
                seen.add(url)
                images.append(url)
        if self.image:
            url = self.image.url.strip()
            if url and url not in seen:
                seen.add(url)
                images.append(url)
        return images if images else self.product.all_images

    @property
    def discount_percent(self):
        if self.mrp and self.mrp > 0:
            return int(((self.mrp - self.price) / self.mrp) * 100)
        return 0

    def __str__(self):
        parts = [self.product.name]
        if self.color:
            parts.append(str(self.color))
        if self.size:
            parts.append(str(self.size))
        return ' / '.join(parts) + f' ({self.sku})'


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='variant_images')
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True, related_name='images')
    color = models.ForeignKey(Color, on_delete=models.SET_NULL, null=True, blank=True)
    image = models.ImageField(upload_to='products/', blank=True, null=True)
    image_url = models.URLField(blank=True, default='')
    is_primary = models.BooleanField(default=False)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ['-is_primary', 'sort_order']
        indexes = [
            models.Index(fields=['product', 'is_primary']),
        ]

    def __str__(self):
        return f"Image for {self.product.name}"


class Cart(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('abandoned', 'Abandoned'),
        ('converted', 'Converted'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.IntegerField(default=1)
    size = models.CharField(max_length=50, blank=True, default='')
    color = models.CharField(max_length=100, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'product', 'variant')
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['user', 'status']),
        ]


class Order(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('allocated', 'Allocated'),
        ('packed', 'Packed'),
        ('shipped', 'Shipped'),
        ('out_for_delivery', 'Out for Delivery'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
        ('returned', 'Returned'),
        # Backward-compat aliases
        ('confirmed', 'Confirmed'),
        ('processing', 'Processing'),
    ]

    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    REFUND_STATUS_CHOICES = [
        ('not_initiated', 'Not Initiated'),
        ('not_applicable', 'Not Applicable'),
        ('processing', 'Processing'),
        ('pending', 'Pending'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    # Orders can only be cancelled by customers before the parcel starts moving.
    CANCELLABLE_STATUSES = {
        'pending', 'confirmed', 'processing', 'allocated', 'packed',
    }
    NON_CANCELLABLE_SHIPPING_STATUSES = {
        'picked_up', 'in_transit', 'out_for_delivery', 'delivered', 'rto',
    }

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    order_number = models.CharField(max_length=20, unique=True)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    billing_address = models.TextField(blank=True, default='')
    billing_state = models.CharField(max_length=100, blank=True, default='')
    customer_gstin = models.CharField(max_length=15, blank=True, default='')
    seller_registration = models.ForeignKey(
        'SellerGSTRegistration',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='orders',
    )
    place_of_supply_state = models.CharField(max_length=100, blank=True, default='')
    place_of_supply_state_code = models.CharField(max_length=2, blank=True, default='')
    shipping_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    shipping_hsn_code = models.CharField(max_length=8, blank=True, default='')
    shipping_gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    shipping_taxable_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_cgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_sgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_igst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')
    payment_method = models.CharField(
        max_length=20,
        choices=[('prepaid', 'Prepaid'), ('cod', 'Cash on Delivery')],
        default='prepaid',
    )
    is_backorder = models.BooleanField(default=False, help_text='Marked when no store has stock')

    # Customer Details
    customer_name = models.CharField(max_length=200, blank=True, default='')
    customer_mobile = models.CharField(max_length=15, blank=True, default='')
    customer_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    customer_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    # Shipping Information
    shipping_address = models.TextField()
    shipping_city = models.CharField(max_length=100)
    shipping_state = models.CharField(max_length=100)
    shipping_zipcode = models.CharField(max_length=20)
    shipping_country = models.CharField(max_length=100, default='India')

    # Cashfree Integration
    cashfree_order_id = models.CharField(max_length=100, blank=True)
    cashfree_payment_session_id = models.CharField(max_length=255, blank=True, default='')
    cashfree_reference_id = models.CharField(max_length=100, blank=True)
    cashfree_payment_status = models.CharField(max_length=50, blank=True)

    assigned_store = models.ForeignKey('Store', on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    reassigned_from = models.ForeignKey('Store', on_delete=models.SET_NULL, null=True, blank=True, related_name='reassigned_orders')
    allocated_at = models.DateTimeField(null=True, blank=True)

    # Shiprocket Integration
    SHIPPING_STATUS_CHOICES = [
        ('', 'Not Shipped'),
        ('shipment_created', 'Shipment Created'),
        ('picked_up', 'Picked Up'),
        ('in_transit', 'In Transit'),
        ('out_for_delivery', 'Out For Delivery'),
        ('delivered', 'Delivered'),
        ('rto', 'RTO'),
        ('cancelled', 'Cancelled'),
    ]
    shiprocket_order_id = models.CharField(max_length=100, blank=True, default='')
    shipment_id = models.CharField(max_length=100, blank=True, default='')
    awb_code = models.CharField(max_length=50, blank=True, default='')
    courier_name = models.CharField(max_length=100, blank=True, default='')
    courier_id = models.CharField(max_length=100, blank=True, default='')
    estimated_shipping_cost = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
    )
    tracking_number = models.CharField(max_length=100, blank=True, default='')
    tracking_url = models.URLField(blank=True, default='')
    shipping_status = models.CharField(max_length=50, blank=True, default='', choices=SHIPPING_STATUS_CHOICES)
    pickup_status = models.CharField(max_length=50, blank=True, default='')
    label_url = models.URLField(blank=True, default='')
    invoice_url = models.URLField(blank=True, default='')
    shiprocket_response = models.TextField(blank=True, default='')

    # Cancellation and automatic refund tracking.
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True, default='')
    refund_status = models.CharField(
        max_length=30,
        choices=REFUND_STATUS_CHOICES,
        default='not_initiated',
    )
    refund_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
    )
    refund_reference = models.CharField(max_length=100, blank=True, default='')
    refund_initiated_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['order_number']),
            models.Index(fields=['status']),
            models.Index(fields=['assigned_store', 'status']),
            models.Index(fields=['is_backorder']),
        ]

    def __str__(self):
        return self.order_number

    @property
    def active_return(self):
        """The non-terminal return linked to this order, if any."""
        for related in self.return_requests.all():
            if not related.is_terminal:
                return related
        return None

    @property
    def can_cancel(self):
        """Whether a customer is still allowed to cancel this order."""
        if self.status not in self.CANCELLABLE_STATUSES:
            return False
        if self.shipping_status in self.NON_CANCELLABLE_SHIPPING_STATUSES:
            return False
        return True

    @property
    def has_refund(self):
        """Whether this order is tracking a customer refund."""
        return self.refund_status in {
            'processing', 'pending', 'completed', 'failed',
        }

    def save(self, *args, **kwargs):
        if not self.order_number:
            self.order_number = f'ORD{self.user.id}{int(time.time())}'
        super().save(*args, **kwargs)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.IntegerField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    mrp = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    sku = models.CharField(max_length=100, blank=True, default='', db_index=True)
    size = models.CharField(max_length=50, blank=True, default='')
    color = models.CharField(max_length=100, blank=True, default='')
    hsn_code = models.CharField(max_length=8, blank=True, default='')
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    taxable_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    sgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    igst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    def __str__(self):
        return f"{self.product.name} - {self.order.order_number}"


class GSTHSNRate(models.Model):
    hsn_code = models.CharField(max_length=8, db_index=True)
    description = models.CharField(max_length=255)
    gst_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['hsn_code', '-effective_from']
        constraints = [
            models.UniqueConstraint(
                fields=['hsn_code', 'effective_from'],
                name='unique_hsn_rate_start_date',
            ),
        ]

    def clean(self):
        if not self.hsn_code.isdigit() or len(self.hsn_code) not in (4, 6, 8):
            raise ValidationError({'hsn_code': 'HSN code must contain 4, 6, or 8 digits.'})
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError({'effective_to': 'End date must not precede start date.'})
        overlapping = GSTHSNRate.objects.filter(
            hsn_code=self.hsn_code,
            effective_from__lte=self.effective_to or date.max,
        ).filter(
            models.Q(effective_to__isnull=True)
            | models.Q(effective_to__gte=self.effective_from)
        )
        if self.pk:
            overlapping = overlapping.exclude(pk=self.pk)
        if overlapping.exists():
            raise ValidationError('The HSN rate validity dates overlap another rate.')

    def __str__(self):
        return f'{self.hsn_code} — {self.gst_rate}% from {self.effective_from}'


class SellerGSTRegistration(models.Model):
    store = models.OneToOneField(
        'Store',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='gst_registration',
        help_text='Leave blank for the central/default seller registration.',
    )
    legal_name = models.CharField(max_length=255)
    gstin = models.CharField(max_length=15, unique=True)
    address = models.TextField()
    state = models.CharField(max_length=100)
    state_code = models.CharField(max_length=2)
    shipping_hsn_code = models.CharField(
        max_length=8,
        blank=True,
        default='',
        help_text='Configure an HSN rate and code here to tax non-free shipping charges.',
    )
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        self.gstin = (self.gstin or '').strip().upper()
        if (
            len(self.gstin) != 15
            or not self.gstin[:2].isdigit()
            or not self.gstin[2:7].isalpha()
            or not self.gstin[7:11].isdigit()
            or not self.gstin[11].isalpha()
            or not self.gstin[12].isalnum()
            or self.gstin[13] != 'Z'
            or not self.gstin[14].isalnum()
        ):
            raise ValidationError({'gstin': 'Enter a valid 15-character GSTIN.'})
        if self.gstin[:2] != self.state_code:
            raise ValidationError({'gstin': 'GSTIN state code must match the registration state code.'})

    def __str__(self):
        return f'{self.legal_name} ({self.gstin})'

    class Meta:
        ordering = ['-is_default', 'legal_name']
        constraints = [
            models.UniqueConstraint(
                fields=['is_default'],
                condition=models.Q(is_default=True, store__isnull=True),
                name='unique_default_central_gst_registration',
            ),
        ]


class InvoiceSequence(models.Model):
    seller_registration = models.ForeignKey(
        SellerGSTRegistration,
        on_delete=models.CASCADE,
        related_name='invoice_sequences',
    )
    financial_year = models.CharField(max_length=9)
    document_type = models.CharField(max_length=3, choices=[('INV', 'Invoice'), ('CN', 'Credit note')])
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['seller_registration', 'financial_year', 'document_type'],
                name='unique_seller_document_sequence',
            ),
        ]


class GSTInvoice(models.Model):
    invoice_number = models.CharField(max_length=30, unique=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='gst_invoices')
    seller_registration = models.ForeignKey(
        SellerGSTRegistration,
        on_delete=models.PROTECT,
        related_name='invoices',
    )
    invoice_date = models.DateField()
    seller_legal_name = models.CharField(max_length=255)
    seller_gstin = models.CharField(max_length=15)
    seller_address = models.TextField()
    seller_state = models.CharField(max_length=100)
    seller_state_code = models.CharField(max_length=2)
    customer_name = models.CharField(max_length=200)
    customer_gstin = models.CharField(max_length=15, blank=True, default='')
    billing_address = models.TextField()
    billing_state = models.CharField(max_length=100, blank=True, default='')
    shipping_address = models.TextField()
    place_of_supply_state = models.CharField(max_length=100)
    place_of_supply_state_code = models.CharField(max_length=2)
    total_mrp = models.DecimalField(max_digits=12, decimal_places=2)
    total_discount = models.DecimalField(max_digits=12, decimal_places=2)
    taxable_amount = models.DecimalField(max_digits=12, decimal_places=2)
    cgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    sgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    igst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    shipping_charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_hsn_code = models.CharField(max_length=8, blank=True, default='')
    shipping_gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    shipping_taxable_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_cgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_sgst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_igst_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_gst = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    balance_due = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-invoice_date', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['order', 'seller_registration'],
                name='unique_order_seller_gst_invoice',
            ),
        ]

    def __str__(self):
        return self.invoice_number


class GSTInvoiceLine(models.Model):
    invoice = models.ForeignKey(GSTInvoice, on_delete=models.PROTECT, related_name='lines')
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='gst_invoice_lines',
    )
    brand = models.CharField(max_length=100, blank=True, default='')
    product_name = models.CharField(max_length=255)
    sku = models.CharField(max_length=100, blank=True, default='')
    hsn_code = models.CharField(max_length=8)
    quantity = models.PositiveIntegerField()
    mrp = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2)
    selling_price = models.DecimalField(max_digits=12, decimal_places=2)
    taxable_value = models.DecimalField(max_digits=12, decimal_places=2)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2)
    cgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    sgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    igst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['invoice', 'order_item'],
                name='unique_invoice_order_item_line',
            ),
        ]


class GSTCreditNote(models.Model):
    credit_note_number = models.CharField(max_length=30, unique=True)
    invoice = models.ForeignKey(GSTInvoice, on_delete=models.PROTECT, related_name='credit_notes')
    reason = models.CharField(max_length=255)
    issue_date = models.DateField()
    taxable_amount = models.DecimalField(max_digits=12, decimal_places=2)
    cgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    sgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    igst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total_gst = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-issue_date', '-id']

    def __str__(self):
        return self.credit_note_number


class GSTCreditNoteLine(models.Model):
    credit_note = models.ForeignKey(
        GSTCreditNote,
        on_delete=models.PROTECT,
        related_name='lines',
    )
    invoice_line = models.ForeignKey(
        GSTInvoiceLine,
        on_delete=models.PROTECT,
        related_name='credit_note_lines',
    )
    quantity = models.PositiveIntegerField()
    taxable_value = models.DecimalField(max_digits=12, decimal_places=2)
    cgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    sgst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    igst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total_gst = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)


class Review(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    rating = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('product', 'user')


class ContactMessage(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField()
    subject = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    is_resolved = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.name} - {self.subject}"


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone = models.CharField(max_length=15, blank=True, default='')
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, blank=True, default='', choices=[('male','Male'),('female','Female'),('other','Other')])
    profile_photo = models.ImageField(upload_to='profiles/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username}'s profile"


class Address(models.Model):
    ADDRESS_TYPE_CHOICES = [
        ('home', 'Home'),
        ('office', 'Office'),
        ('other', 'Other'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='addresses')
    full_name = models.CharField(max_length=100)
    mobile = models.CharField(max_length=15)
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True, default='')
    area = models.CharField(max_length=100, blank=True, default='')
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    country = models.CharField(max_length=100, default='India')
    pincode = models.CharField(max_length=10)
    address_type = models.CharField(max_length=10, choices=ADDRESS_TYPE_CHOICES, default='home')
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', '-created_at']

    def __str__(self):
        return f"{self.full_name} - {self.address_line1}, {self.city}"


class Wallet(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='wallet')
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_cashback = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    used_cashback = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username}'s wallet: ₹{self.balance}"


class WalletTransaction(models.Model):
    TRANSACTION_TYPES = [
        ('credit', 'Credit'),
        ('debit', 'Debit'),
    ]
    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name='transactions')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    transaction_type = models.CharField(max_length=10, choices=TRANSACTION_TYPES)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.transaction_type} ₹{self.amount} - {self.description[:30]}"


class ReferralCode(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='referral_code')
    code = models.CharField(max_length=20, unique=True, blank=True)
    total_referrals = models.IntegerField(default=0)
    total_earnings = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.code:
            base = (self.user.first_name or self.user.username).upper()[:5]
            suffix = str(random.randint(100, 999))
            self.code = f'{base}{suffix}'
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.username} - {self.code}"


class Referral(models.Model):
    referrer = models.ForeignKey(ReferralCode, on_delete=models.CASCADE, related_name='referrals')
    referred_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    signup_reward = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    purchase_reward = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_purchased = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Referred by {self.referrer.user.username}"


class SupportTicket(models.Model):
    CATEGORY_CHOICES = [
        ('order', 'Order Related'),
        ('refund', 'Refund Related'),
        ('return', 'Return Request'),
        ('product', 'Product Issue'),
        ('payment', 'Payment Issue'),
        ('other', 'Other'),
    ]
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='support_tickets')
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    subject = models.CharField(max_length=255)
    message = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_category_display()} - {self.subject[:30]}"


class Wishlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    added_date = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')

    def __str__(self):
        return f"{self.user.username} - {self.product.name}"


class Store(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='store', null=True, blank=True)
    manager_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=15)
    address = models.TextField()
    store_id = models.CharField(max_length=50, unique=True)
    store_code = models.CharField(max_length=20, unique=True, blank=True, null=True, help_text='Short store code e.g. MUM01')
    city = models.CharField(max_length=100, blank=True, default='')
    state = models.CharField(max_length=100, blank=True, default='')
    pincode = models.CharField(max_length=10, blank=True, default='')
    shiprocket_pickup_location = models.CharField(
        max_length=100,
        blank=True,
        default='',
        help_text='Exact registered pickup location name from Shiprocket.',
    )
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    contact_number = models.CharField(max_length=15, blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['manager_name']
        indexes = [
            models.Index(fields=['store_code']),
            models.Index(fields=['city', 'state']),
            models.Index(fields=['pincode']),
        ]

    def save(self, *args, **kwargs):
        if not self.store_code and self.store_id:
            self.store_code = self.store_id.upper()[:20]
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.manager_name} ({self.store_id})"


class UserStoreAccess(models.Model):
    ROLE_ADMIN = 'admin'
    ROLE_MANAGER = 'store_manager'
    ROLE_USER = 'store_user'
    ROLE_CHOICES = [
        (ROLE_ADMIN, 'Admin'),
        (ROLE_MANAGER, 'Store Manager'),
        (ROLE_USER, 'Store User'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='store_accesses',
    )
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name='user_accesses',
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_USER)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['store__manager_name', 'user__username']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'store'],
                name='unique_user_store_access',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'is_active']),
            models.Index(fields=['store', 'is_active']),
        ]

    def __str__(self):
        return f"{self.user} — {self.store.store_id} ({self.get_role_display()})"


class StoreInventory(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name='inventory')
    variant = models.ForeignKey(ProductVariant, on_delete=models.CASCADE, related_name='store_inventory')
    sku = models.CharField(max_length=100, db_index=True, blank=True, default='')
    color = models.ForeignKey(Color, on_delete=models.SET_NULL, null=True, blank=True)
    size = models.ForeignKey(Size, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.IntegerField(default=0)
    reserved = models.IntegerField(default=0, help_text='Stock reserved for orders / allocation')
    damaged = models.IntegerField(default=0)
    in_transit = models.IntegerField(default=0)
    min_stock = models.IntegerField(default=0)
    max_stock = models.IntegerField(default=0)
    reorder_level = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'Store inventory'
        unique_together = ('store', 'variant')
        indexes = [
            models.Index(fields=['sku']),
            models.Index(fields=['store', 'sku']),
        ]

    def save(self, *args, **kwargs):
        if not self.sku and self.variant:
            self.sku = self.variant.sku
        if not self.color and self.variant and self.variant.color:
            self.color = self.variant.color
        if not self.size and self.variant and self.variant.size:
            self.size = self.variant.size
        super().save(*args, **kwargs)

    @property
    def available(self):
        return self.quantity - self.reserved - self.damaged

    @property
    def saleable(self):
        return max(0, self.available - self.in_transit)

    def __str__(self):
        return f"{self.store.store_id} - {self.sku}: {self.quantity}"


class Shipment(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('picked', 'Picked Up'),
        ('in_transit', 'In Transit'),
        ('out_for_delivery', 'Out For Delivery'),
        ('delivered', 'Delivered'),
        ('failed', 'Failed'),
        ('rto', 'RTO'),
    ]
    order = models.ForeignKey('Order', on_delete=models.CASCADE, related_name='shipments')
    shipment_id = models.CharField(max_length=100, blank=True, default='')
    awb_code = models.CharField(max_length=50, blank=True, default='')
    courier_name = models.CharField(max_length=100, blank=True, default='')
    tracking_number = models.CharField(max_length=100, blank=True, default='')
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Shipment {self.shipment_id or self.awb_code or '#'} for {self.order.order_number}"


class TrackingHistory(models.Model):
    order = models.ForeignKey('Order', on_delete=models.CASCADE, related_name='tracking_history')
    status = models.CharField(max_length=50)
    location = models.CharField(max_length=255, blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'Tracking history'

    def __str__(self):
        return f"{self.order.order_number} - {self.status}"


class Branch(models.Model):
    name = models.CharField(max_length=100, unique=True)
    location = models.CharField(max_length=255, blank=True, default='')
    store = models.ForeignKey(
        Store,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='branches',
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class BranchStock(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='stock_items')
    variant = models.ForeignKey(ProductVariant, on_delete=models.CASCADE, related_name='branch_stock')
    stock = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('branch', 'variant')
        verbose_name_plural = 'Branch stock'

    def __str__(self):
        return f"{self.branch.name} - {self.variant.sku}: {self.stock}"


class ImportLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    file_name = models.CharField(max_length=255)
    imported_count = models.IntegerField(default=0)
    failed_count = models.IntegerField(default=0)
    error_report = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.file_name} ({self.created_at.date()})"


class LoginOTP(models.Model):
    email = models.EmailField()
    otp = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    is_used = models.BooleanField(default=False)

    def is_expired(self):
        return timezone.now() > self.created_at + timedelta(minutes=10)

    def __str__(self):
        return f"{self.email} - {self.otp}"


class HomeBanner(models.Model):
    title = models.CharField(max_length=200, blank=True, default='')
    subtitle = models.CharField(max_length=300, blank=True, default='')
    image = models.ImageField(upload_to='home/banners/')
    mobile_image = models.ImageField(upload_to='home/banners/mobile/', blank=True, null=True)
    link_url = models.URLField(blank=True, default='/products/')
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', '-created_at']

    def __str__(self):
        return self.title or f'Banner #{self.pk}'


class HomeSection(models.Model):
    SECTION_TYPES = [
        ('text_image', 'Text + Image'),
        ('gallery', 'Image Gallery'),
        ('features', 'Features Strip'),
        ('custom_html', 'Custom HTML'),
    ]
    title = models.CharField(max_length=200)
    subtitle = models.CharField(max_length=300, blank=True, default='')
    section_type = models.CharField(max_length=20, choices=SECTION_TYPES, default='text_image')
    image = models.ImageField(upload_to='home/sections/', blank=True, null=True)
    description = models.TextField(blank=True, default='')
    button_text = models.CharField(max_length=100, blank=True, default='')
    button_url = models.CharField(max_length=300, blank=True, default='/')
    custom_html = models.TextField(blank=True, default='', help_text='Raw HTML for custom section')
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    position = models.CharField(max_length=20, choices=[
        ('before_products', 'Before Products'),
        ('after_products', 'After Products'),
        ('bottom', 'Bottom of Page'),
    ], default='bottom')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', '-created_at']

    def __str__(self):
        return self.title


class NewsletterSubscriber(models.Model):
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Newsletter subscriber'
        verbose_name_plural = 'Newsletter subscribers'

    def __str__(self):
        return self.email


# ---------------------------------------------------------------------------
# Smart Returns & Reverse Pickup
#
# A return NEVER creates a new customer-facing sales order. Every record below
# points back to the original Order via ``ReturnRequest.order``. The Return ID
# is an internal tracking reference only (it is not an order/invoice number).
# ---------------------------------------------------------------------------

class ReturnRequest(models.Model):
    STATUS_RETURN_REQUESTED = 'return_requested'
    STATUS_PARTNER_SELECTED = 'partner_selected'
    STATUS_PAYMENT_PENDING = 'payment_pending'
    STATUS_PAYMENT_SUCCESSFUL = 'payment_successful'
    STATUS_REVERSE_PICKUP_BOOKED = 'reverse_pickup_booked'
    STATUS_PICKUP_SCHEDULED = 'pickup_scheduled'
    STATUS_PRODUCT_PICKED_UP = 'product_picked_up'
    STATUS_IN_TRANSIT = 'in_transit'
    STATUS_DELIVERED_TO_WAREHOUSE = 'delivered_to_warehouse'
    STATUS_QUALITY_CHECK_PENDING = 'quality_check_pending'
    STATUS_RETURN_APPROVED = 'return_approved'
    STATUS_RETURN_REJECTED = 'return_rejected'
    STATUS_REFUND_INITIATED = 'refund_initiated'
    STATUS_RETURN_COMPLETED = 'return_completed'

    STATUS_CHOICES = [
        (STATUS_RETURN_REQUESTED, 'Return Requested'),
        (STATUS_PARTNER_SELECTED, 'Delivery Partner Selected'),
        (STATUS_PAYMENT_PENDING, 'Payment Pending'),
        (STATUS_PAYMENT_SUCCESSFUL, 'Payment Successful'),
        (STATUS_REVERSE_PICKUP_BOOKED, 'Reverse Pickup Booked'),
        (STATUS_PICKUP_SCHEDULED, 'Pickup Scheduled'),
        (STATUS_PRODUCT_PICKED_UP, 'Product Picked Up'),
        (STATUS_IN_TRANSIT, 'In Transit'),
        (STATUS_DELIVERED_TO_WAREHOUSE, 'Delivered to Warehouse'),
        (STATUS_QUALITY_CHECK_PENDING, 'Quality Check Pending'),
        (STATUS_RETURN_APPROVED, 'Return Approved'),
        (STATUS_RETURN_REJECTED, 'Return Rejected'),
        (STATUS_REFUND_INITIATED, 'Refund Initiated'),
        (STATUS_RETURN_COMPLETED, 'Return Completed'),
    ]

    REASON_CHOICES = [
        ('damaged', 'Product arrived damaged'),
        ('wrong_item', 'Wrong item delivered'),
        ('size_fit', 'Size / fit issue'),
        ('quality', 'Quality not as expected'),
        ('changed_mind', 'Changed my mind'),
        ('other', 'Other'),
    ]

    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('failed', 'Failed'),
    ]

    TERMINAL_STATUSES = (STATUS_RETURN_COMPLETED, STATUS_RETURN_REJECTED)
    # A reverse pickup must never be booked before a confirmed payment.
    BOOKABLE_STATUSES = (
        STATUS_PAYMENT_SUCCESSFUL,
        STATUS_REVERSE_PICKUP_BOOKED,
        STATUS_PICKUP_SCHEDULED,
    )

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='return_requests')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='return_requests'
    )
    return_id = models.CharField(max_length=40, unique=True, editable=False, db_index=True)
    status = models.CharField(
        max_length=40, choices=STATUS_CHOICES, default=STATUS_RETURN_REQUESTED, db_index=True
    )
    reason = models.CharField(max_length=30, choices=REASON_CHOICES, default='other')
    reason_details = models.TextField(blank=True, default='')

    # Pickup address snapshot — the customer may edit it for this return only.
    pickup_name = models.CharField(max_length=200, blank=True, default='')
    pickup_address = models.TextField(blank=True, default='')
    pickup_city = models.CharField(max_length=100, blank=True, default='')
    pickup_state = models.CharField(max_length=100, blank=True, default='')
    pickup_pincode = models.CharField(max_length=20, blank=True, default='')
    pickup_phone = models.CharField(max_length=20, blank=True, default='')

    # Live rate comparison (snapshot retained for audit even if APIs change).
    rates_snapshot = models.TextField(blank=True, default='')
    quotes_fetched_at = models.DateTimeField(null=True, blank=True)
    selected_rate = models.ForeignKey(
        'ReturnPartnerRate', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+',
    )
    selected_provider = models.CharField(max_length=40, blank=True, default='')
    selected_provider_name = models.CharField(max_length=120, blank=True, default='')
    selected_courier_id = models.CharField(max_length=100, blank=True, default='')

    # Money: actual logistics cost + hidden platform charge = customer payment.
    actual_shipping_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    platform_charge = models.DecimalField(max_digits=10, decimal_places=2, default=20)
    customer_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    # Payment is recorded against the original Order ID and this Return ID.
    payment_status = models.CharField(
        max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending', db_index=True
    )
    payment_attempts = models.PositiveIntegerField(default=0)
    cashfree_order_id = models.CharField(max_length=100, blank=True, default='', db_index=True)
    cashfree_payment_session_id = models.CharField(max_length=255, blank=True, default='')
    cashfree_reference_id = models.CharField(max_length=100, blank=True, default='')
    payment_transaction_id = models.CharField(max_length=100, blank=True, default='')
    gateway_response = models.TextField(blank=True, default='')
    paid_at = models.DateTimeField(null=True, blank=True)

    # Reverse pickup / logistics records.
    reverse_awb = models.CharField(max_length=100, blank=True, default='', db_index=True)
    shiprocket_order_id = models.CharField(max_length=100, blank=True, default='')
    shipment_id = models.CharField(max_length=100, blank=True, default='')
    courier_name = models.CharField(max_length=150, blank=True, default='')
    tracking_url = models.URLField(blank=True, default='')
    tracking_status = models.CharField(max_length=100, blank=True, default='')
    pickup_status = models.CharField(max_length=100, blank=True, default='')
    booking_error = models.TextField(blank=True, default='')
    booked_at = models.DateTimeField(null=True, blank=True)
    last_tracking_sync = models.DateTimeField(null=True, blank=True)
    logistics_response = models.TextField(blank=True, default='')

    # Quality check / refund records.
    qc_notes = models.TextField(blank=True, default='')
    rejection_reason = models.TextField(blank=True, default='')
    refund_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    refund_status = models.CharField(max_length=40, blank=True, default='not_initiated')
    refund_reference = models.CharField(max_length=100, blank=True, default='')
    refund_initiated_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['order', 'status']),
            models.Index(fields=['status', 'payment_status']),
        ]

    def save(self, *args, **kwargs):
        if not self.return_id:
            self.return_id = f'RET{uuid.uuid4().hex[:12].upper()}'
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.return_id} (order {self.order.order_number})'

    @property
    def is_terminal(self):
        return self.status in self.TERMINAL_STATUSES

    @property
    def has_active_return(self):
        return not self.is_terminal


class ReturnItem(models.Model):
    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.CASCADE, related_name='items'
    )
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, related_name='return_items')
    quantity = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=30, choices=ReturnRequest.REASON_CHOICES, blank=True, default='')

    class Meta:
        unique_together = ('return_request', 'order_item')

    def __str__(self):
        return f'{self.order_item.sku or self.order_item.product.name} x {self.quantity}'


class ReturnPartnerRate(models.Model):
    """One live reverse-pickup quote from one delivery partner."""

    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.CASCADE, related_name='partner_rates'
    )
    provider = models.CharField(max_length=40, db_index=True)
    provider_name = models.CharField(max_length=120, blank=True, default='')
    courier_id = models.CharField(max_length=100, blank=True, default='')
    courier_name = models.CharField(max_length=150, blank=True, default='')
    actual_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    platform_charge = models.DecimalField(max_digits=10, decimal_places=2, default=20)
    customer_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    estimated_days = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    is_available = models.BooleanField(default=True)
    raw_quote = models.TextField(blank=True, default='')
    quoted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['actual_charge', 'provider', 'courier_id']
        unique_together = ('return_request', 'provider', 'courier_id')

    def __str__(self):
        return f'{self.provider_name or self.provider}: ₹{self.customer_charge}'


class ReturnStatusHistory(models.Model):
    """Immutable audit trail of every return status change."""

    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.CASCADE, related_name='history'
    )
    status = models.CharField(max_length=40, choices=ReturnRequest.STATUS_CHOICES)
    note = models.TextField(blank=True, default='')
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.return_request.return_id}: {self.get_status_display()}'


class ReturnPaymentTransaction(models.Model):
    """One gateway attempt for return shipping — never a sales order/invoice."""

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('failed', 'Failed'),
    ]

    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.CASCADE, related_name='payment_transactions'
    )
    gateway = models.CharField(max_length=40, default='cashfree')
    gateway_order_id = models.CharField(max_length=100, db_index=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    reference_id = models.CharField(max_length=100, blank=True, default='')
    gateway_response = models.TextField(blank=True, default='')
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.gateway_order_id}: {self.status}'
