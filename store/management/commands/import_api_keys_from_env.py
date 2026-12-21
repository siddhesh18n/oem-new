"""Seed encrypted API configurations from existing .env values (additive only).

Run once after deploying the feature:
    python manage.py import_api_keys_from_env

Existing configurations are never overwritten, and credential values are never
printed. The command reads the same .env file the admin panel manages.
"""

from django.core.management.base import BaseCommand

from store.api_key_services import import_env_configs


class Command(BaseCommand):
    help = 'Create encrypted API key records from already-configured .env variables.'

    def handle(self, *args, **options):
        result = import_env_configs()
        for name in result['created']:
            self.stdout.write(self.style.SUCCESS(f'Imported {name} from .env.'))
        for name in result['skipped']:
            self.stdout.write(f'Skipped {name}: already exists or no credentials found.')
        self.stdout.write(
            self.style.SUCCESS(f"Done. {len(result['created'])} configuration(s) imported.")
        )
