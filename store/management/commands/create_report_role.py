from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from store.services.admin_reporting import REPORT_FIELDS


class Command(BaseCommand):
    help = (
        "PostgreSQL only: create the restricted role used by admin SQL reports "
        "(column-level SELECT on the report allow-list) and let the app user switch to it."
    )

    def handle(self, *args, **options):
        if connection.vendor != 'postgresql':
            raise CommandError('Only needed for PostgreSQL.')
        role = getattr(settings, 'REPORT_DB_ROLE', '') or 'report_reader'
        q = connection.ops.quote_name
        app_user = settings.DATABASES['default']['USER']
        with connection.cursor() as c:
            c.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [role])
            if not c.fetchone():
                c.execute('CREATE ROLE ' + q(role) + ' NOLOGIN')
            c.execute('GRANT ' + q(role) + ' TO ' + q(app_user))
            c.execute('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM ' + q(role))
            c.execute('GRANT USAGE ON SCHEMA public TO ' + q(role))
            for model, names in REPORT_FIELDS.items():
                attmap = {f.attname: f.column for f in model._meta.fields}
                cols = [attmap[n] for n in names]
                c.execute('GRANT SELECT (' + ', '.join(q(x) for x in cols) + ') ON '
                          + q(model._meta.db_table) + ' TO ' + q(role))
        self.stdout.write(self.style.SUCCESS(f'Role {role!r} ready. Set REPORT_DB_ROLE={role} in .env.'))
