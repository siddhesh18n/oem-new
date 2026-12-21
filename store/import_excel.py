"""
Marketplace Excel Import Utility for OWNEATMART.

Usage:
    python import_excel.py <file_path> [--no-update]

Examples:
    python import_excel.py products.xlsx
    python import_excel.py products.csv --no-update

Rules:
    - One SKU = One Product (strictly SKU-based, never duplicates)
    - Color + Size = Product Variant
    - Barcode belongs to Variant (must be unique)
    - Images belong to Color Variant
    - Image URLs separated by | — ALL images are stored
    - Invalid rows are skipped with detailed error messages

Required Columns:
    SKU, Product Name, Brand, Category, Color, Size, Barcode, Price, Stock, Image URL

Optional Columns:
    Parent Category, MRP, Description, Gender, Discount, HSN Code, Variant SKU
"""

import os
import sys
import django
import decimal
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'watch_store.settings')
django.setup()

from store.import_utils import import_products_from_file


def validate_file(file_path):
    if not os.path.exists(file_path):
        raise FileNotFoundError(f'File not found: {file_path}')
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in ('.csv', '.xlsx'):
        raise ValueError(f'Unsupported file format: {ext}. Use .csv or .xlsx')
    return ext


def print_report(result):
    print('=' * 60)
    print('IMPORT REPORT')
    print('=' * 60)
    print(f'  Products Created:      {result["created"]}')
    print(f'  Products Updated:      {result["updated"]}')
    print(f'  Variants Created:      {result.get("variants_created", 0)}')
    print(f'  Variants Updated:      {result.get("variants_updated", 0)}')
    print(f'  Images Stored:         {result.get("images_stored", 0)}')
    print(f'  Errors:                {len(result["errors"])}')
    print('=' * 60)

    if result['errors']:
        print('\nERRORS:')
        for err in result['errors'][:20]:
            print(f'  - {err}')
        if len(result['errors']) > 20:
            print(f'  ... and {len(result["errors"]) - 20} more errors.')

    total = result['created'] + result['updated']
    print(f'\nTotal products processed: {total}')


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    file_path = sys.argv[1]
    update_existing = '--no-update' not in sys.argv

    try:
        ext = validate_file(file_path)

        print(f'Importing from: {file_path}')
        print(f'Update existing: {update_existing}')
        print()

        with open(file_path, 'rb') as f:
            result = import_products_from_file(f, ext, update_existing)

        print_report(result)

        if result['errors']:
            sys.exit(2)

    except FileNotFoundError as e:
        print(f'ERROR: {e}')
        sys.exit(1)
    except ValueError as e:
        print(f'ERROR: {e}')
        sys.exit(1)
    except Exception as e:
        print(f'ERROR: {str(e)}')
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
