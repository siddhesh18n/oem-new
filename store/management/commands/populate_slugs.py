from django.core.management.base import BaseCommand
from store.models import Product, Brand, MainCategory, SubCategory


class Command(BaseCommand):
    help = 'Populate missing slugs for all models'

    def handle(self, *args, **options):
        models = [
            (Product, 'slug', ['name']),
            (Brand, 'slug', ['name']),
            (MainCategory, 'slug', ['name']),
            (SubCategory, 'slug', ['name']),
        ]
        for model_class, slug_field, source_fields in models:
            updated = 0
            for obj in model_class.objects.filter(**{f'{slug_field}__in': ['', None]}):
                source = ' '.join(str(getattr(obj, f)) for f in source_fields if getattr(obj, f))
                if source.strip():
                    obj.save()
                    updated += 1
            if updated:
                self.stdout.write(self.style.SUCCESS(
                    f'Populated {updated} slugs in {model_class.__name__}'
                ))
            else:
                self.stdout.write(f'No missing slugs in {model_class.__name__}')
