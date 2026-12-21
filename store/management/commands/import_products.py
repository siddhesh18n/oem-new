"""
Management command to import products from a CSV or Excel file.

Usage:
    python manage.py import_products <file_path>
    python manage.py import_products <file_path> --no-update
    python manage.py import_products <file_path> --no-images
    python manage.py import_products <file_path> --batch-size=500
    python manage.py import_products <file_path> --dry-run
"""

import os
import json
from django.core.management.base import BaseCommand, CommandError
from store.import_utils import import_products_from_file
from store.services.import_service import import_products
from store.models import ImportLog


class Command(BaseCommand):
    help = 'Import products from an Excel (.xlsx) or CSV file'

    def add_arguments(self, parser):
        parser.add_argument('file_path', type=str, help='Path to the .xlsx or .csv file')
        parser.add_argument('--no-update', action='store_true',
                            help='Skip updating existing products (creates only new ones)')
        parser.add_argument('--no-images', action='store_true',
                            help='Skip downloading images from URLs')
        parser.add_argument('--batch-size', type=int, default=500,
                            help='Rows per transaction batch (default: 500)')
        parser.add_argument('--dry-run', action='store_true',
                            help='Validate the file without importing')
        parser.add_argument('--json', action='store_true',
                            help='Output results as JSON')

    def handle(self, *args, **options):
        file_path = options['file_path']
        update_existing = not options['no_update']
        download_images = not options['no_images']
        dry_run = options['dry_run']
        output_json = options['json']

        if not os.path.exists(file_path):
            raise CommandError(f'File not found: {file_path}')

        ext = os.path.splitext(file_path)[1].lower()
        if ext not in ('.csv', '.xlsx'):
            raise CommandError(f'Unsupported file format: {ext}. Use .csv or .xlsx')

        if dry_run:
            self.stdout.write(self.style.WARNING(f'[DRY RUN] Validating: {file_path}'))
            with open(file_path, 'rb') as f:
                if ext == '.csv':
                    import csv
                    f.seek(0)
                    try:
                        raw = f.read().decode('utf-8-sig')
                        reader = csv.DictReader(raw.splitlines())
                        headers = reader.fieldnames
                        row_count = sum(1 for _ in reader)
                        self.stdout.write(f'  Detected: CSV')
                        self.stdout.write(f'  Headers ({len(headers)}): {", ".join(headers)}')
                        self.stdout.write(f'  Data rows: {row_count}')
                        self.stdout.write(self.style.SUCCESS('File is valid'))
                    except Exception as e:
                        raise CommandError(f'Invalid CSV file: {e}')
                else:
                    try:
                        import openpyxl
                        f.seek(0)
                        wb = openpyxl.load_workbook(f, read_only=True)
                        ws = wb.active
                        headers = [str(c) if c else '' for c in next(ws.iter_rows(values_only=True))]
                        row_count = ws.max_row - 1 if ws.max_row else 0
                        self.stdout.write(f'  Detected: Excel')
                        self.stdout.write(f'  Headers ({len(headers)}): {", ".join(headers)}')
                        self.stdout.write(f'  Data rows: {row_count}')
                        wb.close()
                        self.stdout.write(self.style.SUCCESS('File is valid'))
                    except ImportError:
                        raise CommandError('openpyxl is required for .xlsx files')
                    except Exception as e:
                        raise CommandError(f'Invalid Excel file: {e}')
            return

        self.stdout.write(f'Importing products from: {file_path}')
        self.stdout.write(f'  Update existing: {update_existing}')
        self.stdout.write(f'  Download images: {download_images}')
        self.stdout.write(f'  Batch size: {options["batch_size"]}')

        with open(file_path, 'rb') as f:
            result = import_products_from_file(f, ext, update_existing, download_images)

        if output_json:
            output = {
                'created': result['created'],
                'updated': result['updated'],
                'variants_created': result['variants_created'],
                'variants_updated': result['variants_updated'],
                'images_downloaded': result['images_downloaded'],
                'images_stored': result['images_stored'],
                'errors': result['errors'],
                'success': len(result['errors']) == 0,
            }
            self.stdout.write(json.dumps(output, indent=2))
            return

        self.stdout.write(self.style.SUCCESS(f'  Created: {result["created"]}'))
        self.stdout.write(self.style.SUCCESS(f'  Updated: {result["updated"]}'))
        self.stdout.write(self.style.SUCCESS(f'  Variants created: {result["variants_created"]}'))
        self.stdout.write(self.style.SUCCESS(f'  Variants updated: {result["variants_updated"]}'))
        self.stdout.write(self.style.SUCCESS(f'  Images downloaded: {result["images_downloaded"]}'))

        if result['errors']:
            self.stdout.write(self.style.WARNING(f'  Errors: {len(result["errors"])}'))
            for err in result['errors'][:20]:
                self.stdout.write(self.style.ERROR(f'    - {err}'))
            if len(result['errors']) > 20:
                self.stdout.write(self.style.WARNING(f'    ... and {len(result["errors"]) - 20} more errors.'))
        else:
            self.stdout.write(self.style.SUCCESS('  No errors'))

        total = result['created'] + result['updated']
        self.stdout.write(self.style.SUCCESS(f'Done. Processed {total} products.'))
