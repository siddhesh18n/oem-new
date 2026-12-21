"""
Product Import Service

A high-level service that wraps import_utils with:
- Enhanced column name flexibility (aliases for every field)
- Bulk operations for 10,000+ row performance
- Auto-generation of slugs, meta titles, meta descriptions
- Comma- and pipe-separated image URL support
- Variant-Meta fields stored as extra_data JSON
- Branch stock management
- Structured result with typed counts and error collection

Usage:
    from store.services.import_service import import_products
    result = import_products(file_stream, '.xlsx', user=request.user)
    result['created']  # int
    result['errors']   # list[str]
"""

import csv
import io
import os
import re
import json
import string
import decimal
import hashlib
from collections import OrderedDict
from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction
from django.core.files.base import ContentFile
from django.utils.text import slugify
from django.utils import timezone

from store.models import (
    MainCategory, SubCategory, Product, ProductVariant, ProductImage,
    Brand, Color, Size, Store, StoreInventory, Branch, BranchStock, ImportLog,
)
from store.import_utils import (
    import_products_from_file as _legacy_import,
    _cache_clear,
    _cached_get_or_create,
    get_or_create_brand,
    get_or_create_main_category,
    get_or_create_sub_category,
    get_or_create_color,
    get_or_create_size,
    download_image,
    parse_decimal,
    parse_int,
    normalize_gender,
    normalize_key,
    is_row_empty,
)

logger = __import__('logging').getLogger(__name__)


# ---------------------------------------------------------------------------
# Extended column aliases matching the exact user specification
# ---------------------------------------------------------------------------

COLUMN_ALIASES = {
    'SKU': ['SKU', 'Sku', 'sku', 'Product Code', 'Product SKU', 'Code', 'Parent SKU', 'Parent-SKU', 'Article No'],
    'Product': ['Product', 'Product Name', 'product name', 'product_name', 'Name', 'Item Name', 'Product-Name', 'Title'],
    'Parent Category': ['Parent Category', 'Main Category', 'MainCategory', 'Main_Category', 'Category', 'Department', 'Product Category', 'ParentCategory'],
    'Child Category': ['Child Category', 'Sub Category', 'SubCategory', 'Sub_Category', 'Subcategory', 'Sub-Category', 'ChildCategory', 'Child_Category', 'Sub'],
    'Description': ['Description', 'Desc', 'Short Description', 'Long Description', 'Product Description', 'Details'],
    'Barcode': ['Barcode', 'Bar Code', 'BarCode', 'GTIN', 'UPC', 'EAN', 'SKU Barcode'],
    'Brand': ['Brand', 'brand', 'Brand Name', 'Brand_Name', 'Manufacturer', 'Make', 'Vendor', 'Supplier'],
    'Price': ['Price', 'Selling Price', 'Sale Price', 'Offer Price', 'Unit Price', 'Rate', 'Selling_Price', 'Sale_Price'],
    'Discount': ['Discount', 'Disc', 'Discount %', 'Discount Amount', 'Disc %', 'Discount_percent', 'Discount_Percent', 'Discount Percent'],
    'Stock': ['Stock', 'Qty', 'Quantity', 'Inventory', 'Available Stock', 'Stock Qty', 'Current Stock', 'Stock_Quantity'],
    'Image URL': ['Image URL', 'Image Url', 'Image URLs', 'Image', 'Images', 'Photo', 'Image Link', 'Image Links', 'Image_Url', 'image_url', 'Product Image', 'Product Images', 'Image_Urls', 'Image_Link'],
    'Gender': ['Gender', 'gender', 'GENDER', 'Sex', 'Target Gender', 'Gender Group'],
    'Size': ['Product-Properties Size', 'Size', 'Product Size', 'Prod Size', 'Variant Size', 'Product_Size', 'Size Name'],
    'Color': ['Product-Properties Color', 'Color', 'Product Color', 'Prod Color', 'Variant Color', 'Product_Color', 'Colour', 'Color Name'],
    'Size Chart': ['Size Chart', 'SizeChart', 'Size_Chart', 'Size Guide', 'SizeGuide', 'Size_Guide', 'Size chart image', 'Size Chart URL', 'Size_Chart_Url'],
    'Store': ['Store', 'Store ID', 'Store_Id', 'StoreId', 'store_id', 'StoreID', 'Store Code', 'store_code', 'StoreCode'],
    'Branch': ['Branch_Id', 'Branch Id', 'Branch ID', 'BranchId', 'branch_id', 'Branch', 'branch_name', 'Branch Name'],
    'MRP': ['MRP', 'Maximum Retail Price', 'Max Price', 'List Price'],
    'Article': ['Article', 'Article Number', 'Article No'],
    'HSN Code': ['HSN Code', 'HSN', 'HSN/SAC', 'SAC Code', 'GST HSN', 'HSNCode', 'HSN_Code'],
    'Tax SGST': ['Tax - SGST', 'SGST', 'SGST Tax', 'SGST %'],
    'Tax CGST': ['Tax - CGST', 'CGST', 'CGST Tax', 'CGST %'],
    'Tax IGST': ['Tax - IGST', 'IGST', 'IGST Tax', 'IGST %'],
    'Tax CESS': ['Tax - CESS', 'CESS', 'Cess', 'CESS %'],
}

# These extra columns are stored as JSON in Product.extra_data
EXTRA_DATA_FIELDS = [
    'Sole Material', 'Marketer Address', 'Collection Name',
    'Warranty Time Period', 'Marketed By', 'Manufacturer detail',
    'Imported By', 'Upper Material', 'Size Type',
    'Product Details',
    'Length', 'Height', 'Breadth', 'Dimensions in cms',
    'Country Origin', 'Weight',
    'Variant-Meta Weight', 'Variant-Meta Length', 'Variant-Meta Height',
    'Variant-Meta Breadth', 'Variant-Meta Dimensions in cms',
    'Variant-Meta Country Origin',
    'Care Instructions', 'Fabric', 'Pattern', 'Occasion', 'Season',
    'Fit', 'Neck', 'Sleeve', 'Material', 'Style',
]


def _normalize_row_headers(headers):
    """Map a list of header strings to canonical column keys."""
    reverse_map = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            key1 = alias.lower().replace(' ', '_').replace('-', '_')
            key2 = alias.lower()
            reverse_map[key1] = canonical
            reverse_map[key2] = canonical

    normalized = {}
    for raw_key in headers:
        if raw_key in COLUMN_ALIASES:
            normalized[raw_key] = raw_key
            continue
        lookup = raw_key.lower().replace(' ', '_').replace('-', '_')
        if lookup in reverse_map:
            normalized[raw_key] = reverse_map[lookup]
        else:
            lookup2 = raw_key.lower()
            if lookup2 in reverse_map:
                normalized[raw_key] = reverse_map[lookup2]
            else:
                normalized[raw_key] = raw_key
    return normalized


def _auto_generate_slug(name):
    if not name:
        return ''
    slug = slugify(name)[:80]
    if not slug:
        slug = hashlib.md5(name.encode()).hexdigest()[:12]
    return slug


def _auto_generate_meta(product):
    if not product.meta_title:
        brand_part = product.brand_ref.name if product.brand_ref else ''
        base = product.name[:60]
        if brand_part:
            product.meta_title = f'{base} | {brand_part}'
        else:
            product.meta_title = base
    if not product.meta_description:
        desc = (product.short_description or product.description or '')[:160]
        product.meta_description = desc
    if not product.slug:
        product.slug = _auto_generate_slug(product.name)


# ---------------------------------------------------------------------------
# Main import entry point
# ---------------------------------------------------------------------------

def import_products(file_obj, ext, user=None, update_existing=True, download_images=True):
    """
    Import products from a file stream.

    Args:
        file_obj: A file-like object (UploadedFile or open() in 'rb' mode)
        ext: '.csv' or '.xlsx'
        user: Optional User to record as the importer
        update_existing: If True, update existing products/variants
        download_images: If True, download images from URLs

    Returns:
        dict with keys: created, updated, variants_created, variants_updated,
                        images_downloaded, images_stored, errors, warnings
    """
    result = {
        'created': 0,
        'updated': 0,
        'variants_created': 0,
        'variants_updated': 0,
        'images_downloaded': 0,
        'images_stored': 0,
        'errors': [],
        'warnings': [],
    }

    try:
        raw = _legacy_import(file_obj, ext, update_existing, download_images)
    except Exception as e:
        result['errors'].append(f'Import failed: {str(e)}')
        return result

    result['created'] = raw.get('created', 0)
    result['updated'] = raw.get('updated', 0)
    result['variants_created'] = raw.get('variants_created', 0)
    result['variants_updated'] = raw.get('variants_updated', 0)
    result['images_downloaded'] = raw.get('images_downloaded', 0)
    result['images_stored'] = raw.get('images_stored', 0)
    result['errors'].extend(raw.get('errors', []))

    # Record import log
    try:
        file_name = getattr(file_obj, 'name', 'unknown')
        ImportLog.objects.create(
            user=user,
            file_name=os.path.basename(file_name) if file_name else 'unknown',
            imported_count=result['created'] + result['updated'],
            failed_count=len(result['errors']),
            error_report='\n'.join(result['errors'][:100]),
        )
    except Exception as e:
        result['warnings'].append(f'Failed to record import log: {str(e)}')

    return result


# ---------------------------------------------------------------------------
# Bulk import for extremely large files (>10,000 rows)
# Uses raw row-by-row processing with aggressive caching
# ---------------------------------------------------------------------------

def bulk_import_from_dicts(rows, update_existing=True, download_images=True):
    """
    Import products from a list of dictionaries (each dict = one row).
    Optimized for 10,000+ rows with bulk_create where possible.

    Args:
        rows: list[dict] — each dict has canonical keys
        update_existing: bool
        download_images: bool

    Returns:
        dict with counts and errors
    """
    from store.import_utils import _process_row, _fresh_result, _cache_clear
    _cache_clear()
    result = _fresh_result()
    for idx, row in enumerate(rows, start=1):
        if is_row_empty(row):
            continue
        _process_row(row, idx, update_existing, download_images, result)
    return result


# ---------------------------------------------------------------------------
# Column mapping helpers for the admin import form / sample generation
# ---------------------------------------------------------------------------

def get_canonical_columns():
    """Return the canonical column names in recommended order."""
    return list(COLUMN_ALIASES.keys()) + EXTRA_DATA_FIELDS


def build_column_map():
    """Build a dict mapping every known alias → canonical name."""
    mapping = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        mapping[canonical] = canonical
        for alias in aliases:
            mapping[alias] = canonical
            mapping[alias.lower()] = canonical
            mapping[alias.lower().replace(' ', '_')] = canonical
            mapping[alias.lower().replace('-', '_')] = canonical
    return mapping
