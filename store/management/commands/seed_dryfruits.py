"""Create the dry-fruit category structure and pack sizes.

Safe to run more than once: existing rows are left as they are.
It creates NO products and NO prices - you add those in the admin.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from store.models import MainCategory, Size, SubCategory

CATALOG = [
    ('Nuts', 'Almonds, cashews, walnuts, pistachios and more.',
     ['Almonds', 'Cashews', 'Walnuts', 'Pistachios', 'Hazelnuts']),
    ('Dried Fruits', 'Raisins, dates, figs, apricots and other dried fruits.',
     ['Raisins', 'Dates', 'Figs (Anjeer)', 'Apricots', 'Prunes', 'Cranberries']),
    ('Seeds & Mixes', 'Seeds and ready-to-eat mixes.',
     ['Chia Seeds', 'Pumpkin Seeds', 'Sunflower Seeds', 'Trail Mixes']),
    ('Gift Packs', 'Gift boxes and hampers for festivals and occasions.',
     ['Festive Hampers', 'Premium Gift Boxes']),
]

# Each sellable product needs at least one variant with a pack size, because the
# product page enables "Add to Cart" only after a pack size is chosen.
PACK_SIZES = ['100 g', '250 g', '500 g', '1 kg']


class Command(BaseCommand):
    help = 'Create dry-fruit categories, sub categories and pack sizes (no products).'

    @transaction.atomic
    def handle(self, *args, **options):
        created = {'main': 0, 'sub': 0, 'size': 0}

        for main_order, (main_name, description, subs) in enumerate(CATALOG, start=1):
            main, was_created = MainCategory.objects.get_or_create(
                name=main_name,
                defaults={'description': description, 'sort_order': main_order, 'is_active': True},
            )
            created['main'] += int(was_created)
            for sub_order, sub_name in enumerate(subs, start=1):
                _, was_created = SubCategory.objects.get_or_create(
                    main_category=main,
                    name=sub_name,
                    defaults={'sort_order': sub_order, 'is_active': True},
                )
                created['sub'] += int(was_created)

        for order, name in enumerate(PACK_SIZES, start=1):
            _, was_created = Size.objects.get_or_create(name=name, defaults={'sort_order': order})
            created['size'] += int(was_created)

        self.stdout.write(self.style.SUCCESS(
            'Created %(main)d categories, %(sub)d sub categories and %(size)d pack sizes '
            '(existing ones were left unchanged).' % created))
        self.stdout.write('Next: add products in the admin. Every product needs at least one variant with a pack size.')
