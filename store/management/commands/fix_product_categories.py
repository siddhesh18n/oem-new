"""
Management command to retroactively assign MainCategory/SubCategory
to products that were imported without sub_category links.

Usage:
    python manage.py fix_product_categories
    python manage.py fix_product_categories --dry-run
"""

import re
from django.core.management.base import BaseCommand
from store.models import Product, MainCategory, SubCategory


CATEGORY_RULES = [
    {
        'main': 'Footwear',
        'sub': 'Running',
        'keywords': ['running', 'runfalcon', 'supernova', 'ultraboost', 'ultrarun',
                      'galaxy', 'questar', 'response', 'duramo', 'solar', 'adistar',
                      'alpharun', 'adistreak', 'vultrun', 'runmet', 'runfalcon',
                      'saber run', 'adipower', 'climacool', 'bounce'],
    },
    {
        'main': 'Footwear',
        'sub': 'Football',
        'keywords': ['football', 'copa', 'predator', 'f50', 'crazyfast',
                      'deportivo', 'messi'],
    },
    {
        'main': 'Footwear',
        'sub': 'Slides',
        'keywords': ['slide', 'bobs', 'floater', 'sandal', 'adisist',
                      'bentton', 'moary', 'opez'],
    },
    {
        'main': 'Footwear',
        'sub': 'Sneakers',
        'keywords': ['sneaker', 'casual', 'grand court', 'stan smith',
                      'samba', 'handball', 'midcity', 'starfire',
                      'basketball', 'tennis'],
    },
    {
        'main': 'Footwear',
        'sub': 'Cricket',
        'keywords': ['cricket'],
    },
    {
        'main': 'Footwear',
        'sub': 'General',
        'keywords': [],  # fallback for any remaining footwear
    },
    {
        'main': 'Apparel',
        'sub': 'Tights',
        'keywords': ['tights', 'leggings', 'pants'],
    },
    {
        'main': 'Apparel',
        'sub': 'T-Shirts',
        'keywords': ['t-shirt', 'tshirt', 'top', 'shirt'],
    },
    {
        'main': 'Apparel',
        'sub': 'General',
        'keywords': [],
    },
]


def classify_product(product):
    """Determine (main_category_name, sub_category_name) for a product based on its name."""
    name_lower = product.name.lower()

    for rule in CATEGORY_RULES:
        if not rule['keywords']:
            continue
        for kw in rule['keywords']:
            if kw in name_lower:
                return rule['main'], rule['sub']

    # Fallback heuristics
    shoe_words = ['shoe', 'boot', 'sneaker', 'slide', 'sandal', 'clog']
    if any(w in name_lower for w in shoe_words):
        return 'Footwear', 'General'

    apparel_words = ['tights', 'shirt', 't-shirt', 'jacket', 'hoodie', 'short',
                     'pant', 'top', 'dress', 'leggings']
    if any(w in name_lower for w in apparel_words):
        return 'Apparel', 'General'

    # Default: if product has no size variants, likely apparel
    if product.variants.filter(size__isnull=False).exists():
        return 'Footwear', 'General'
    return 'Footwear', 'General'


class Command(BaseCommand):
    help = 'Assign MainCategory/SubCategory to products missing sub_category'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Show what would be changed without saving',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        products = Product.objects.filter(
            is_active=True, sub_category__isnull=True
        ).prefetch_related('variants')

        if not products.exists():
            self.stdout.write(self.style.SUCCESS('All products already have categories.'))
            return

        self.stdout.write(f'Found {products.count()} products without sub_category.\n')

        cat_cache = {}
        sub_cache = {}

        updated = 0
        for p in products:
            main_name, sub_name = classify_product(p)

            if main_name not in cat_cache:
                cat, _ = MainCategory.objects.get_or_create(name=main_name)
                cat_cache[main_name] = cat
                if not _:
                    self.stdout.write(f'  MainCategory "{main_name}" already exists.')
                else:
                    self.stdout.write(f'  Created MainCategory "{main_name}".')

            main_cat = cat_cache[main_name]

            sub_key = (main_name, sub_name)
            if sub_key not in sub_cache:
                sub, _ = SubCategory.objects.get_or_create(
                    name=sub_name,
                    main_category=main_cat,
                    defaults={'is_active': True},
                )
                sub_cache[sub_key] = sub
                if not _:
                    self.stdout.write(f'  SubCategory "{sub_name}" under "{main_name}" already exists.')
                else:
                    self.stdout.write(f'  Created SubCategory "{sub_name}" under "{main_name}".')

            sub_cat = sub_cache[sub_key]

            if not dry_run:
                p.sub_category = sub_cat
                p.save(update_fields=['sub_category'])

            updated += 1
            self.stdout.write(
                f'  {"[DRY RUN] " if dry_run else ""}'
                f'Product "{p.name}" -> {main_name} / {sub_name}'
            )

        action = 'Would update' if dry_run else 'Updated'
        self.stdout.write(self.style.SUCCESS(
            f'\n{action} {updated} products.'
        ))
