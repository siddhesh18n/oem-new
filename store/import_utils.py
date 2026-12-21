"""
Bulk Product Import Utility — OPTIMIZED for speed.

Supports Excel (.xlsx) and CSV files using the downloadable catalog template,
including category, tax, variant, seven image URL, and product detail fields.

Rules:
  - One SKU = One Product (never create duplicates)
  - Color + Size = Product Variant
  - Barcode belongs to Variant (unique across all variants)
  - Images are stored as URLs in Product and ProductImage records
  - Product detail columns are stored on Product; other extra columns remain in JSON
  - Invalid rows are skipped with detailed error messages

OPTIMIZED:
  - Batch lookups for all FK objects upfront (Brand, Category, Color, Size)
  - Single atomic transaction for entire import
  - bulk_create for new Products/Variants/Images
  - bulk_update for existing Products/Variants
  - Batched StoreInventory upserts
  - Image downloads skipped during bulk import for speed
"""

import csv
import io
import os
import re
import time
import decimal
import hashlib
from collections import OrderedDict
from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction, connection
from django.core.files.base import ContentFile

from .models import MainCategory, SubCategory, Product, ProductVariant, ProductImage, Brand, Color, Size, Store, StoreInventory, Branch

# ---------------------------------------------------------------------------
# Column mapping
# ---------------------------------------------------------------------------

COLUMN_MAP = OrderedDict([
    ('SKU', 'sku'),
    ('Product', 'product_name'),
    ('Parent Category', 'parent_category'),
    ('Child Category', 'child_category'),
    ('Description', 'description'),
    ('Barcode', 'barcode'),
    ('Brand', 'brand'),
    ('Tax - SGST', 'gst_sgst'),
    ('Tax - CGST', 'gst_cgst'),
    ('Tax - IGST', 'gst_igst'),
    ('Tax - CESS', 'gst_cess'),
    ('HSN Code', 'hsn_code'),
    ('Variant - name', 'variant_name'),
    ('Variant - SKU', 'variant_sku'),
    ('Price', 'price'),
    ('Discount', 'discount'),
    ('Stock', 'stock'),
    ('Image URL', 'image_url'),
    ('Gender', 'gender'),
    ('Product-Properties Size', 'size'),
    ('Product-Properties Color', 'color'),
    ('Size Chart', 'size_chart'),
])

EXTRA_FIELDS = [
    'Store', 'Branch_Id', 'Sole Material', 'Marketer Address', 'Collection Name',
    'Warranty Time Period', 'Marketed By', 'Manufacturer detail',
    'Imported By', 'Upper Material', 'Size Type', 'Article', 'Size Chart',
    'Product Details', 'Length', 'Height', 'Breadth', 'Dimensions in cms',
    'Country Origin', 'Weight',
    'Variant-Meta Weight', 'Variant-Meta Length', 'Variant-Meta Height',
    'Variant-Meta Breadth', 'Variant-Meta Dimensions in cms',
    'Variant-Meta Country Origin',
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalize_key(key):
    return key.strip().replace('\ufeff', '').replace('\u200b', '')


def parse_decimal(value):
    if value is None:
        return decimal.Decimal('0')
    if isinstance(value, (int, float, decimal.Decimal)):
        return decimal.Decimal(str(value))
    cleaned = str(value).strip().replace(',', '').replace(' ', '')
    if not cleaned:
        return decimal.Decimal('0')
    try:
        return decimal.Decimal(cleaned)
    except decimal.InvalidOperation:
        return decimal.Decimal('0')


def parse_int(value):
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    cleaned = str(value).strip().replace(',', '').replace(' ', '')
    if not cleaned:
        return 0
    try:
        return int(float(cleaned))
    except (ValueError, TypeError):
        return 0


def is_row_empty(row):
    if not row:
        return True
    values = [v for v in row.values() if v is not None]
    str_values = [str(v).strip() for v in values if str(v).strip()]
    return len(str_values) == 0

# ---------------------------------------------------------------------------
# Lookup / creation helpers (with in-memory caching for bulk performance)
# ---------------------------------------------------------------------------

_cache = {}


def _cache_clear():
    _cache.clear()


def _cached_get_or_create(model, field, value, defaults=None):
    key = (model.__name__, field, str(value))
    if key in _cache:
        return _cache[key]
    kwargs = {field: value}
    obj, _ = model.objects.get_or_create(**kwargs, defaults=defaults or {})
    _cache[key] = obj
    return obj


def get_or_create_brand(name):
    if not name:
        return None
    return _cached_get_or_create(Brand, 'name', name.strip())


def get_or_create_main_category(name):
    if not name or not name.strip():
        return None
    return _cached_get_or_create(MainCategory, 'name', name.strip())


def get_or_create_sub_category(name, main_category=None):
    if not name or not name.strip():
        return None
    name = name.strip()
    if not main_category:
        main_category, _ = MainCategory.objects.get_or_create(name='General')
    sub, _ = SubCategory.objects.get_or_create(
        name=name,
        defaults={'main_category': main_category},
    )
    if main_category and sub.main_category_id != main_category.pk:
        sub.main_category = main_category
        sub.save(update_fields=['main_category'])
    return sub


def get_or_create_color(name):
    if not name:
        return None
    return _cached_get_or_create(Color, 'name', name.strip())


def get_or_create_size(name):
    if not name:
        return None
    return _cached_get_or_create(Size, 'name', name.strip())


_CATEGORY_KEYWORDS = {
    ('Footwear', 'Running'): ['running', 'runfalcon', 'supernova', 'ultraboost', 'ultrarun',
        'galaxy', 'questar', 'response', 'duramo', 'solar', 'adistar',
        'vultrun', 'runmet', 'saber run', 'climacool', 'bounce', 'alpha'],
    ('Footwear', 'Football'): ['football', 'copa', 'predator', 'f50', 'crazyfast',
        'deportivo', 'messi'],
    ('Footwear', 'Slides'): ['slide', 'bobs', 'floater', 'sandal', 'adisist',
        'bentton', 'moary', 'opez'],
    ('Footwear', 'Sneakers'): ['sneaker', 'casual', 'grand court', 'stan smith',
        'samba', 'handball', 'midcity', 'starfire', 'basketball', 'tennis'],
    ('Footwear', 'Cricket'): ['cricket'],
}


def _auto_category_from_name(product_name):
    """Categories are not guessed from the product name any more.

    Fill Parent_Category and Sub_Category in the Excel file instead
    (for example Nuts / Almonds).
    """
    return None


def normalize_gender(gender):
    if not gender:
        return ''
    g = gender.strip().lower()
    mapping = {
        'men': 'men', 'male': 'men', 'man': 'men', 'm': 'men',
        'women': 'women', 'female': 'women', 'woman': 'women', 'f': 'women', 'ladies': 'women',
        'kids': 'kids', 'kid': 'kids', 'child': 'kids', 'children': 'kids', 'k': 'kids',
        'unisex': 'unisex', 'uni': 'unisex', 'all': 'unisex', 'u': 'unisex',
    }
    return mapping.get(g, g)

# ---------------------------------------------------------------------------
# Image download (disabled in fast mode)
# ---------------------------------------------------------------------------

def download_image(url, product_sku, index=0):
    """Download a single image from *url* and return a Django ContentFile
    ready to be stored on an ImageField.  Returns ``None`` on failure."""
    if not url:
        return None
    url = url.strip()
    if not url.startswith(('http://', 'https://')):
        return None
    try:
        import requests
        resp = requests.get(url, timeout=15, stream=True, allow_redirects=True)
        if resp.status_code != 200:
            return None
        content_type = resp.headers.get('content-type', '')
        if 'image' not in content_type:
            return None
        raw = resp.content
        if len(raw) < 100:
            return None
        ext = _guess_extension(content_type, url)
        name = f'{product_sku or "product"}_{index}{ext}'
        return ContentFile(raw, name=name)
    except requests.RequestException:
        return None


def _guess_extension(content_type, url):
    mapping = {
        'image/jpeg': '.jpg', 'image/jpg': '.jpg',
        'image/png': '.png',
        'image/gif': '.gif',
        'image/webp': '.webp',
    }
    ct = content_type.lower()
    if ct in mapping:
        return mapping[ct]
    path = urlparse(url).path.lower()
    match = re.search(r'\.(jpe?g|png|gif|webp)(\?|$)', path)
    if match:
        return '.' + match.group(1)
    return '.jpg'


def _product_image_upload_path(instance, filename):
    return os.path.join('products', filename)

# ---------------------------------------------------------------------------
# Column name aliases (flexible import)
# ---------------------------------------------------------------------------

COLUMN_ALIASES = {
    'SKU': ['SKU', 'Sku', 'sku', 'Product Code', 'Product SKU', 'Code', 'Parent SKU', 'Parent-SKU'],
    'Product': ['Product', 'Product Name', 'product name', 'product_name', 'Name', 'Item Name', 'Product-Name'],
    'Parent Category': ['Parent Category', 'Parent_Category', 'Paraent_Category', 'Main Category', 'MainCategory', 'Main_Category', 'Category', 'Department', 'Product Category', 'ParentCategory'],
    'Child Category': ['Child Category', 'Sub Category', 'SubCategory', 'Sub_Category', 'Subcategory', 'Sub-Category', 'ChildCategory', 'Child_Category', 'Sub'],
    'Description': ['Description', 'Desc', 'Short Description', 'Long Description', 'Product Description'],
    'Barcode': ['Barcode', 'Bar Code', 'BarCode', 'GTIN', 'UPC', 'EAN', 'SKU Barcode'],
    'Brand': ['Brand', 'brand', 'Brand Name', 'Brand_Name', 'Manufacturer', 'Make', 'Vendor'],
    'Tax - SGST': ['Tax - SGST', 'Tax_SGST', 'SGST', 'SGST Tax', 'SGST %'],
    'Tax - CGST': ['Tax - CGST', 'Tax_CGST', 'CGST', 'CGST Tax', 'CGST %'],
    'Tax - IGST': ['Tax - IGST', 'Tax_IGST', 'IGST', 'IGST Tax', 'IGST %'],
    'Tax - CESS': ['Tax - CESS', 'Tax_CESS', 'CESS', 'Cess', 'CESS %'],
    'HSN Code': ['HSN Code', 'HSN', 'HSN/SAC', 'SAC Code', 'GST HSN', 'HSNCode', 'HSN_Code'],
    'Variant - name': ['Variant - name', 'Variant_name', 'Variant Name', 'Variant-Name', 'Variant Name/Color', 'Color/Variant', 'Variant Name/Colour'],
    'Variant - SKU': ['Variant - SKU', 'Variant_SKU', 'Variant SKU', 'Variant-SKU', 'Child SKU', 'Sub SKU', 'Size SKU', 'Variant_sku'],
    'Price': ['Price', 'Selling Price', 'Sale Price', 'Offer Price', 'Unit Price', 'Rate', 'Selling_Price', 'Sale_Price'],
    'Discount': ['Discount', 'Disc', 'Discount %', 'Discount Amount', 'Disc %', 'Discount_percent', 'Discount_Percent'],
    'Stock': ['Stock', 'Qty', 'Quantity', 'Inventory', 'Available Stock', 'Stock Qty', 'Current Stock', 'Stock_Quantity'],
    'Image URL': ['Image URL', 'Image Url', 'Image URLs', 'Image', 'Images', 'Photo', 'Image Link', 'Image Links', 'Image_Url', 'image_url', 'Product Image', 'Product Images', 'Image_Urls', 'Image_Link'],
    'Gender': ['Gender', 'gender', 'GENDER', 'Sex', 'Target Gender', 'Gender Group'],
    'Product-Properties Size': ['Product-Properties Size', 'Product_Properties_Size', 'Size', 'Product Size', 'Prod Size', 'Variant Size', 'Product_Size', 'Size Name'],
    'Product-Properties Color': ['Product-Properties Color', 'Product_Properties_Color', 'Color', 'Product Color', 'Prod Color', 'Variant Color', 'Product_Color', 'Colour', 'Color Name'],
    'Size Chart': ['Size Chart', 'SizeChart', 'Size_Chart', 'Size Guide', 'SizeGuide', 'Size_Guide', 'Size chart image', 'Size Chart URL', 'Size_Chart_Url'],
    'Store': ['Store', 'Store ID', 'Store_Id', 'StoreId', 'store_id', 'StoreID', 'Store Code', 'store_code', 'StoreCode'],
    'Branch_Id': ['Branch_Id', 'Branch Id', 'Branch ID', 'BranchId', 'branch_id', 'Branch', 'branch_name', 'Branch Name'],
    'Article': ['Article', 'Article No', 'Article Number'],
}

EXTRA_FIELD_ALIASES = {
    'Variant_id': 'Variant ID',
    'Sole_Material': 'Sole Material',
    'Marketer_Address': 'Marketer Address',
    'Collection_Name': 'Collection Name',
    'Warranty_Time_Period': 'Warranty Time Period',
    'Marketed_By': 'Marketed By',
    'Manufacturer_detail': 'Manufacturer detail',
    'Imported_By': 'Imported By',
    'Upper_Material': 'Upper Material',
    'Size_Type': 'Size Type',
    'Product_Details': 'Product Details',
    'Dimensions_in_cms': 'Dimensions in cms',
    'Country_Origin': 'Country Origin',
    'Variant_Meta_Weight': 'Variant-Meta Weight',
    'Variant_Meta_Length': 'Variant-Meta Length',
    'Variant_Meta_Height': 'Variant-Meta Height',
    'Variant_Meta_Breadth': 'Variant-Meta Breadth',
    'Variant_Meta_Dimensions_in_cms': 'Variant-Meta Dimensions in cms',
    'Variant_Meta_Country_Origin': 'Variant-Meta Country Origin',
}

EXTRA_PRODUCT_FIELD_MAP = {
    'Variant ID': 'external_variant_id',
    'Sole Material': 'sole_material',
    'Marketer Address': 'marketer_address',
    'Collection Name': 'collection_name',
    'Warranty Time Period': 'warranty_time_period',
    'Marketed By': 'marketed_by',
    'Manufacturer detail': 'manufacturer_detail',
    'Imported By': 'imported_by',
    'Upper Material': 'upper_material',
    'Size Type': 'size_type',
    'Product Details': 'product_details',
    'Length': 'length',
    'Height': 'height',
    'Breadth': 'breadth',
    'Dimensions in cms': 'dimensions_in_cms',
    'Country Origin': 'country_origin',
    'Weight': 'weight',
    'Variant-Meta Weight': 'variant_meta_weight',
    'Variant-Meta Length': 'variant_meta_length',
    'Variant-Meta Height': 'variant_meta_height',
    'Variant-Meta Breadth': 'variant_meta_breadth',
    'Variant-Meta Dimensions in cms': 'variant_meta_dimensions_in_cms',
    'Variant-Meta Country Origin': 'variant_meta_country_origin',
}


def _normalize_row(row):
    """Map row keys from any supported alias to the canonical key."""
    if not row:
        return row

    reverse_map = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            reverse_map[alias.lower().replace(' ', '_').replace('-', '_')] = canonical
            reverse_map[alias.lower()] = canonical
    for alias, canonical in EXTRA_FIELD_ALIASES.items():
        reverse_map[alias.lower().replace(' ', '_').replace('-', '_')] = canonical
        reverse_map[alias.lower()] = canonical

    normalized = {}
    used_keys = set()
    image_urls = []
    for raw_key, value in row.items():
        lookup_key = raw_key.lower().replace(' ', '_').replace('-', '_')
        if lookup_key.startswith('image_url_') and lookup_key[10:].isdigit():
            image_index = int(lookup_key[10:])
            if 1 <= image_index <= 7 and value and str(value).strip():
                normalized[f'Image_URL_{image_index}'] = str(value).strip()
                image_urls.append(str(value).strip())
            continue
        if raw_key in COLUMN_ALIASES:
            normalized[raw_key] = value
            used_keys.add(raw_key)
        else:
            if lookup_key in reverse_map:
                canonical = reverse_map[lookup_key]
                if canonical not in used_keys:
                    normalized[canonical] = value
                    used_keys.add(canonical)
            else:
                lookup_key2 = raw_key.lower()
                if lookup_key2 in reverse_map:
                    canonical = reverse_map[lookup_key2]
                    if canonical not in used_keys:
                        normalized[canonical] = value
                        used_keys.add(canonical)
                else:
                    normalized[raw_key] = value

    combined_urls = []
    existing_image_value = normalized.get('Image URL', '')
    if existing_image_value:
        combined_urls.extend(str(existing_image_value).split('|'))
    combined_urls.extend(image_urls)
    combined_urls = list(dict.fromkeys(url.strip() for url in combined_urls if url.strip()))
    if combined_urls:
        normalized['Image URL'] = '|'.join(combined_urls)
    return normalized


# ---------------------------------------------------------------------------
# Row processing (fast mode — no image download, batched DB operations)
# ---------------------------------------------------------------------------

def _process_row_fast(row, row_num, update_existing, result, products_to_create, products_to_update, variants_to_create, variants_to_update, images_to_create, store_inventories, branch_updates):
    """Process a single row in fast mode — collect objects for batch DB insert."""

    def val(key):
        v = row.get(key)
        if v is None:
            return ''
        return str(v).strip()

    sku = val('SKU')
    product_name = val('Product')
    parent_cat_name = val('Parent Category')
    child_cat_name = val('Child Category')
    description = val('Description')
    barcode = val('Barcode')
    brand_name = val('Brand')
    hsn_code = val('HSN Code')
    variant_name = val('Variant - name')
    variant_sku = val('Variant - SKU')
    image_url = val('Image URL')
    gender = val('Gender')
    size_name = val('Product-Properties Size')
    color_name = val('Product-Properties Color')
    size_chart = val('Size Chart')
    if not size_name:
        size_name = val('Size')
    if not color_name:
        color_name = val('Color')
    image_urls = {
        f'image_url_{idx}': val(f'Image_URL_{idx}')
        for idx in range(1, 8)
    }

    if not color_name and variant_name:
        color_name = variant_name

    # --- validation ---
    errors = []
    if not sku:
        errors.append(f'Row {row_num}: SKU is required.')
    if not product_name:
        errors.append(f'Row {row_num}: Product name is required.')

    price = parse_decimal(row.get('Price', 0))

    stock_raw = row.get('Stock')
    if stock_raw is not None:
        stock_str = str(stock_raw).strip().replace(',', '').replace(' ', '')
        if stock_str:
            try:
                stock_val = int(float(stock_str))
                if stock_val < 0:
                    errors.append(f'Row {row_num}: Stock must be positive, got "{stock_raw}".')
            except (ValueError, TypeError):
                errors.append(f'Row {row_num}: Stock "{stock_raw}" is not a valid number.')
        stock = parse_int(stock_raw)
    else:
        stock = 0

    discount = parse_decimal(row.get('Discount', 0))
    mrp_val = parse_decimal(row.get('Price', 0))
    if mrp_val == 0:
        mrp_val = price

    gender = normalize_gender(gender)

    if errors:
        result['errors'].extend(errors)
        return

    # --- resolve FK objects (from cache) ---
    brand_obj = get_or_create_brand(brand_name)
    main_cat_obj = get_or_create_main_category(parent_cat_name)
    sub_cat_obj = get_or_create_sub_category(child_cat_name, main_category=main_cat_obj)

    if not sub_cat_obj and product_name:
        sub_cat_obj = _auto_category_from_name(product_name)

    color_obj = get_or_create_color(color_name)
    size_obj = get_or_create_size(size_name)

    # --- collect extra data ---
    extra = {}
    for field_name in EXTRA_FIELDS:
        raw = row.get(field_name)
        if raw is not None and str(raw).strip():
            extra[field_name] = str(raw).strip()

    product_attributes = {
        field_name: val(column_name)
        for column_name, field_name in EXTRA_PRODUCT_FIELD_MAP.items()
        if val(column_name)
    }
    product_attributes.update({
        'parent_category_name': parent_cat_name,
        'child_category_name': child_cat_name,
        'variant_name': variant_name,
        'variant_sku': variant_sku,
        'article': val('Article'),
        'size': size_name,
        'color': color_name,
        'barcode': barcode,
        **image_urls,
    })
    if image_url:
        product_attributes['image_url'] = image_url

    # --- tax fields ---
    gst_sgst = parse_decimal(row.get('Tax - SGST', 0))
    gst_cgst = parse_decimal(row.get('Tax - CGST', 0))
    gst_igst = parse_decimal(row.get('Tax - IGST', 0))
    gst_cess = parse_decimal(row.get('Tax - CESS', 0))

    # --- check if product already exists (in-memory check for batch) ---
    product = None
    for p in products_to_create + products_to_update:
        if p.sku == sku:
            product = p
            break

    if not product:
        product = Product.objects.filter(sku=sku).first()

    if not product:
        product = Product(
            name=product_name,
            sku=sku,
            description=description,
            price=price,
            mrp=mrp_val,
            brand_ref=brand_obj,
            sub_category=sub_cat_obj,
            gender=gender,
            is_active=True,
            hsn_code=hsn_code,
            gst_sgst=gst_sgst,
            gst_cgst=gst_cgst,
            gst_igst=gst_igst,
            gst_cess=gst_cess,
            discount=discount,
            brand=brand_name or '',
            extra_data=extra,
            size_chart=size_chart,
            stock=stock,
            **product_attributes,
        )
        products_to_create.append(product)
        result['created'] += 1
    else:
        if update_existing:
            product.name = product_name or product.name
            product.description = description or product.description
            product.price = price
            product.mrp = mrp_val
            product.stock = stock
            product.discount = discount
            product.brand_ref = brand_obj or product.brand_ref
            product.sub_category = sub_cat_obj or product.sub_category
            product.gender = gender or product.gender
            product.brand = brand_name or product.brand
            product.size_chart = size_chart or product.size_chart
            product.hsn_code = hsn_code or product.hsn_code
            product.gst_sgst = gst_sgst
            product.gst_cgst = gst_cgst
            product.gst_igst = gst_igst
            product.gst_cess = gst_cess
            for field_name, value in product_attributes.items():
                if value:
                    setattr(product, field_name, value)
            if extra:
                current = product.extra_data or {}
                current.update(extra)
                product.extra_data = current
            products_to_update.append(product)
            result['updated'] += 1

    # --- Variant ---
    variant_sku_val = variant_sku or sku
    if color_obj or size_obj:
        parts = [sku or 'VAR']
        if color_obj:
            parts.append(color_obj.name.upper().replace(' ', '')[:8])
        if size_obj:
            parts.append(size_obj.name.upper().replace(' ', '')[:8])
        variant_sku_val = variant_sku or '-'.join(parts)

    variant_defaults = {
        'price': price,
        'mrp': mrp_val,
        'stock': stock,
        'barcode': barcode,
        'is_active': True,
    }

    # Only query DB for existing variants if product already has a PK (exists in DB)
    existing_variant = None
    if product.pk is not None:
        # Match by the unique variant-SKU first (this is the variant's business key)
        if variant_sku_val:
            for v in variants_to_create + variants_to_update:
                if v.sku == variant_sku_val:
                    existing_variant = v
                    break

        if not existing_variant:
            # Then fall back to the product + color + size combination
            for v in variants_to_create + variants_to_update:
                if v.product_id == product.pk and v.color_id == (color_obj.pk if color_obj else None) and v.size_id == (size_obj.pk if size_obj else None):
                    existing_variant = v
                    break

        if not existing_variant:
            if variant_sku_val:
                existing_variant = ProductVariant.objects.filter(sku=variant_sku_val).first()

        if not existing_variant:
            existing_variant = ProductVariant.objects.filter(
                product_id=product.pk,
                color=color_obj,
                size=size_obj,
            ).first()

    if existing_variant:
        variant = existing_variant
        if update_existing:
            for attr, v in variant_defaults.items():
                setattr(variant, attr, v)
            if variant_sku_val:
                variant.sku = variant_sku_val
            variants_to_update.append(variant)
            result['variants_updated'] += 1
    else:
        # Ensure the new variant-SKU is unique against already-known variant-SKUs in this batch
        base_sku = variant_sku_val or (f"{product.pk or sku}-{color_obj.pk if color_obj else ''}-{size_obj.pk if size_obj else ''}")
        final_sku = base_sku
        collides = False
        for v in variants_to_create + variants_to_update:
            if v.sku == final_sku:
                collides = True
                break
        if not collides and product.pk is not None:
            collides = ProductVariant.objects.filter(sku=final_sku).exists()
        suffix = 2
        while collides:
            final_sku = f"{base_sku}-{suffix}"
            suffix += 1
            collides = any(v.sku == final_sku for v in variants_to_create + variants_to_update)
            if not collides and product.pk is not None:
                collides = ProductVariant.objects.filter(sku=final_sku).exists()

        variant = ProductVariant(
            product=product,
            color=color_obj,
            size=size_obj,
            sku=final_sku,
            **variant_defaults,
        )
        variants_to_create.append(variant)
        result['variants_created'] += 1

    # --- Images (URL-only, no download in fast mode) ---
    if image_url:
        urls = [u.strip() for u in image_url.split('|') if u.strip()]
        for idx, url in enumerate(urls):
            images_to_create.append(ProductImage(
                product=product,
                variant=variant,
                color=color_obj,
                image_url=url,
                is_primary=(idx == 0),
            ))
            result['images_stored'] += 1

    # --- Store-wise inventory (deferred — processed after batch flush) ---
    store_id_val = val('Store')
    # When the sheet has Stock but no Store column, keep the stock by putting
    # it in the default store instead of leaving only ProductVariant.stock.
    if store_id_val or stock > 0:
        store_inventories.append({
            'store_id': store_id_val,
            'variant_sku': variant.sku,
            'variant': variant,
            'color': color_obj,
            'size': size_obj,
            'quantity': stock,
            'row_num': row_num,
        })

    # --- Branch assignment (deferred — processed after batch flush) ---
    branch_val = val('Branch_Id')
    if branch_val:
        branch_updates.append((product, branch_val, row_num))


# ---------------------------------------------------------------------------
# Batch flush — commit all collected objects to DB in bulk
# ---------------------------------------------------------------------------

BATCH_SIZE = 500


def _batch_flush(products_to_create, products_to_update, variants_to_create, variants_to_update, images_to_create, store_inventories, branch_updates, result):
    """Commit all collected objects to DB using bulk_create / bulk_update."""

    # 1) Bulk create new products (sets .pk on each instance)
    if products_to_create:
        Product.objects.bulk_create(products_to_create, batch_size=BATCH_SIZE)

    # 2) Bulk update existing products
    if products_to_update:
        Product.objects.bulk_update(products_to_update, [
            'name', 'description', 'price', 'mrp', 'discount', 'brand_ref',
            'sub_category', 'gender', 'brand', 'size_chart', 'hsn_code',
            'gst_sgst', 'gst_cgst', 'gst_igst', 'gst_cess', 'extra_data',
            'stock', 'parent_category_name', 'child_category_name',
            'external_variant_id', 'variant_name', 'variant_sku', 'article',
            'size', 'color', 'barcode', 'image_url',
            'image_url_1', 'image_url_2', 'image_url_3', 'image_url_4',
            'image_url_5', 'image_url_6', 'image_url_7',
            'sole_material', 'marketer_address', 'collection_name',
            'warranty_time_period', 'marketed_by', 'manufacturer_detail',
            'imported_by', 'upper_material', 'size_type', 'product_details',
            'length', 'height', 'breadth', 'dimensions_in_cms',
            'country_origin', 'weight', 'variant_meta_weight',
            'variant_meta_length', 'variant_meta_height', 'variant_meta_breadth',
            'variant_meta_dimensions_in_cms', 'variant_meta_country_origin',
        ], batch_size=BATCH_SIZE)

    # 3) Bulk create new variants (now product instances have .pk set)
    if variants_to_create:
        ProductVariant.objects.bulk_create(variants_to_create, batch_size=BATCH_SIZE)

    # 4) Bulk update existing variants
    if variants_to_update:
        ProductVariant.objects.bulk_update(variants_to_update, [
            'price', 'mrp', 'stock', 'barcode', 'sku', 'is_active',
        ], batch_size=BATCH_SIZE)

    # 5) Bulk create images (URL only, no download — product/variant now have .pk)
    if images_to_create:
        ProductImage.objects.bulk_create(images_to_create, batch_size=BATCH_SIZE)

    # 6) Batch upsert store inventories (now variants have .pk)
    default_store = None
    for inv in store_inventories:
        variant = inv['variant']
        if variant.pk is None:
            continue
        store_id_val = inv['store_id']
        if store_id_val:
            store_obj = Store.objects.filter(store_id=store_id_val).first()
            if not store_obj:
                result['errors'].append(
                    f'Row {inv["row_num"]}: Store "{store_id_val}" not found. Skipping store inventory.'
                )
                continue
        else:
            # No Store column in the sheet: use the configured default store,
            # otherwise the first active store. Resolve once per batch.
            if default_store is None:
                configured_id = str(getattr(settings, 'DEFAULT_STORE_ID', '') or '').strip()
                if configured_id:
                    default_store = Store.objects.filter(store_id=configured_id).first()
                    if default_store is None and configured_id.isdigit():
                        default_store = Store.objects.filter(pk=int(configured_id)).first()
                if default_store is None:
                    default_store = Store.objects.filter(is_active=True).order_by('pk').first()
            store_obj = default_store
            if not store_obj:
                result.setdefault('warnings', []).append(
                    f'Row {inv["row_num"]}: Stock is set but no active store is configured; '
                    'keeping it on the catalog only.'
                )
                continue
        StoreInventory.objects.update_or_create(
            store=store_obj,
            variant=variant,
            defaults={
                'sku': variant.sku,
                'color': inv['color'],
                'size': inv['size'],
                'quantity': inv['quantity'],
            },
        )

    # 7) Branch updates (now products have .pk)
    for product, branch_val, row_num in branch_updates:
        if product.pk is None:
            continue
        branch_obj = None
        if branch_val.isdigit():
            branch_obj = Branch.objects.filter(id=int(branch_val)).first()
        if not branch_obj:
            branch_obj = Branch.objects.filter(name=branch_val).first()
        if not branch_obj:
            branch_name = f'Branch {branch_val}'
            branch_obj, created = Branch.objects.get_or_create(
                name=branch_name,
                defaults={'location': ''},
            )
            if created:
                result['warnings'].append(
                    f'Row {row_num}: Branch "{branch_val}" not found. '
                    f'Created new branch "{branch_obj.name}".'
                )
        if product.branch_id != branch_obj.pk:
            product.branch = branch_obj
            Product.objects.filter(pk=product.pk).update(branch=branch_obj)


# ---------------------------------------------------------------------------
# File parsers
# ---------------------------------------------------------------------------

def import_products_from_file(file, ext, update_existing=True, download_images=True):
    """Entry point — parse *file* (a Django UploadFile or binary stream) with
    the given *ext* (``.csv`` or ``.xlsx``) and return a result dict."""

    _cache_clear()

    if ext == '.csv':
        return _import_from_csv(file, update_existing, download_images)
    elif ext == '.xlsx':
        return _import_from_xlsx(file, update_existing, download_images)
    else:
        return {
            'created': 0,
            'updated': 0,
            'variants_created': 0,
            'variants_updated': 0,
            'images_downloaded': 0,
            'images_stored': 0,
            'errors': [f'Unsupported file format: {ext}'],
        }


def _import_from_csv(file, update_existing, download_images):
    result = _fresh_result()

    # SQLite performance optimizations
    _apply_db_optimizations()

    text = file.read().decode('utf-8-sig')
    reader = csv.DictReader(io.StringIO(text))

    products_to_create = []
    products_to_update = []
    variants_to_create = []
    variants_to_update = []
    images_to_create = []
    store_inventories = []
    branch_updates = []

    with transaction.atomic():
        for row_num, row in enumerate(reader, start=1):
            row = {normalize_key(k): v for k, v in row.items()}
            row = _normalize_row(row)
            if is_row_empty(row):
                continue
            _process_row_fast(
                row, row_num, update_existing, result,
                products_to_create, products_to_update,
                variants_to_create, variants_to_update,
                images_to_create, store_inventories, branch_updates,
            )

            # Flush every BATCH_SIZE rows
            if row_num % BATCH_SIZE == 0:
                _batch_flush(
                    products_to_create, products_to_update,
                    variants_to_create, variants_to_update,
                    images_to_create, store_inventories, branch_updates, result,
                )
                products_to_create.clear()
                products_to_update.clear()
                variants_to_create.clear()
                variants_to_update.clear()
                images_to_create.clear()
                store_inventories.clear()
                branch_updates.clear()

        # Final flush
        if products_to_create or products_to_update or variants_to_create or variants_to_update:
            _batch_flush(
                products_to_create, products_to_update,
                variants_to_create, variants_to_update,
                images_to_create, store_inventories, branch_updates, result,
            )

    return result


def _import_from_xlsx(file, update_existing, download_images):
    result = _fresh_result()

    # SQLite performance optimizations
    _apply_db_optimizations()

    try:
        import openpyxl
    except ImportError:
        result['errors'].append('openpyxl is required for .xlsx files. Install: pip install openpyxl')
        return result

    try:
        wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
    except Exception as e:
        result['errors'].append(f'Failed to open workbook: {str(e)}')
        return result

    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    headers = next(rows_iter, None)
    if not headers:
        result['errors'].append('File is empty or has no header row.')
        wb.close()
        return result

    headers = [normalize_key(str(h) if h else '') for h in headers]

    products_to_create = []
    products_to_update = []
    variants_to_create = []
    variants_to_update = []
    images_to_create = []
    store_inventories = []
    branch_updates = []

    with transaction.atomic():
        for row_num, row in enumerate(rows_iter, start=2):
            row_dict = {}
            for i, value in enumerate(row):
                if i < len(headers):
                    h = headers[i]
                    if isinstance(value, str):
                        value = value.strip()
                    elif value is None:
                        value = ''
                    row_dict[h] = value
            row_dict = _normalize_row(row_dict)
            if is_row_empty(row_dict):
                continue
            _process_row_fast(
                row_dict, row_num, update_existing, result,
                products_to_create, products_to_update,
                variants_to_create, variants_to_update,
                images_to_create, store_inventories, branch_updates,
            )

            # Flush every BATCH_SIZE rows
            if row_num % BATCH_SIZE == 0:
                _batch_flush(
                    products_to_create, products_to_update,
                    variants_to_create, variants_to_update,
                    images_to_create, store_inventories, branch_updates, result,
                )
                products_to_create.clear()
                products_to_update.clear()
                variants_to_create.clear()
                variants_to_update.clear()
                images_to_create.clear()
                store_inventories.clear()
                branch_updates.clear()

        # Final flush
        if products_to_create or products_to_update or variants_to_create or variants_to_update:
            _batch_flush(
                products_to_create, products_to_update,
                variants_to_create, variants_to_update,
                images_to_create, store_inventories, branch_updates, result,
            )

    wb.close()
    return result


def _apply_db_optimizations():
    """Apply SQLite-specific PRAGMA settings for faster bulk inserts."""
    if connection.vendor != 'sqlite':
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA cache_size=-64000")
            cursor.execute("PRAGMA temp_store=MEMORY")
    except Exception:
        pass


def _fresh_result():
    return {
        'created': 0,
        'updated': 0,
        'variants_created': 0,
        'variants_updated': 0,
        'images_downloaded': 0,
        'images_stored': 0,
        'errors': [],
        'warnings': [],
    }
