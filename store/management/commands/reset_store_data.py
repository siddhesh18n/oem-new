"""Remove the previous store's catalogue (and optionally orders / customers).

Safe by design:
  * Without --execute nothing is changed: it only prints what WOULD be removed.
  * --execute also needs a database backup made in the last 24 hours (--backup-file)
    and the exact phrase in --confirm.
  * Everything runs in one transaction: if anything fails, nothing is deleted.
  * Admin / staff accounts, stores, branches, integrations, API keys and GST settings
    are never touched.

Typical use:
  python manage.py reset_store_data --orders                      (preview)
  python manage.py reset_store_data --orders --execute \
      --backup-file /app/config/pre-reset-backup.sql --confirm "DELETE ALL STORE DATA"
"""
import time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models.deletion import ProtectedError

from store import models as m

PHRASE = 'DELETE ALL STORE DATA'


def _all(name):
    model = getattr(m, name, None)
    return model.objects.all() if model is not None else None


class Command(BaseCommand):
    help = 'Delete the old store catalogue (and optionally orders and customers). Preview by default.'

    def add_arguments(self, parser):
        parser.add_argument('--orders', action='store_true',
                            help='Also delete orders, shipments, returns and tracking '
                                 '(refused if GST invoices exist).')
        parser.add_argument('--customers', action='store_true',
                            help='Also delete customer accounts (never staff or superusers), '
                                 'their addresses, wallets, newsletter and contact messages. Needs --orders.')
        parser.add_argument('--execute', action='store_true',
                            help='Really delete. Without this flag nothing is changed.')
        parser.add_argument('--backup-file',
                            help='Path (as seen by this command) to a database backup made in the last 24 hours.')
        parser.add_argument('--confirm', help='Type exactly: ' + PHRASE)

    # ------------------------------------------------------------------ plan
    def _plan(self, with_orders, with_customers):
        steps = []  # (label, queryset, deleted_directly)

        def add(label, qs, direct=True):
            if qs is not None:
                steps.append((label, qs, direct))

        if with_orders:
            add('Return items', _all('ReturnItem'))
            add('Return status history', _all('ReturnStatusHistory'))
            add('Return payments', _all('ReturnPaymentTransaction'))
            add('Return requests', _all('ReturnRequest'))
            add('Order tracking history', _all('TrackingHistory'))
            add('Shipments', _all('Shipment'))
            add('Orders (with their line items)', _all('Order'))

        add('Cart items', _all('Cart'))
        add('Wishlist items', _all('Wishlist'))
        add('Reviews', _all('Review'))
        add('Store stock records', _all('StoreInventory'))
        add('Branch stock records', _all('BranchStock'))
        add('Products', _all('Product'))
        add('   (their variants - removed with products)', _all('ProductVariant'), direct=False)
        add('   (their images - removed with products)', _all('ProductImage'), direct=False)
        add('Brand size charts', _all('BrandSizeChart'))
        add('Brands', _all('Brand'))
        add('Sub categories', _all('SubCategory'))
        add('Main categories', _all('MainCategory'))
        add('Legacy categories', _all('Category'))
        add('Colours', _all('Color'))
        add('Sizes', _all('Size'))
        add('Home banners', _all('HomeBanner'))
        add('Home sections', _all('HomeSection'))
        add('Import logs', _all('ImportLog'))

        if with_customers:
            User = get_user_model()
            add('Newsletter subscribers', _all('NewsletterSubscriber'))
            add('Contact messages', _all('ContactMessage'))
            add('Support tickets', _all('SupportTicket'))
            add('Login OTP records', _all('LoginOTP'))
            add('Customer accounts (non-staff)', User.objects.filter(is_staff=False, is_superuser=False))
        return steps

    def _preconditions(self, with_orders, with_customers):
        Product = getattr(m, 'Product')
        Order = getattr(m, 'Order')
        Invoice = getattr(m, 'GSTInvoice', None)

        if with_orders and Invoice is not None and Invoice.objects.exists():
            raise CommandError(
                'GST invoices exist (%d). They are legal records and are NOT deleted by this command. '
                'Keep them, or ask your accountant how to archive them first.' % Invoice.objects.count()
            )
        if not with_orders and Product.objects.exists() and Order.objects.exists():
            raise CommandError(
                'There are %d orders that refer to products. Deleting the products would silently remove '
                'those order lines. Re-run with --orders to remove the old orders as well (test data), '
                'or keep the catalogue.' % Order.objects.count()
            )
        if with_customers and not with_orders and Order.objects.exists():
            raise CommandError('--customers needs --orders when orders exist (orders belong to customers).')

    # ---------------------------------------------------------------- handle
    def handle(self, *args, **opts):
        with_orders, with_customers = opts['orders'], opts['customers']
        self._preconditions(with_orders, with_customers)
        steps = self._plan(with_orders, with_customers)

        self.stdout.write(self.style.MIGRATE_HEADING('\nThis would remove:'))
        for label, qs, direct in steps:
            self.stdout.write('  %7d  %s' % (qs.count(), label))

        User = get_user_model()
        self.stdout.write(self.style.MIGRATE_HEADING('\nThis is always kept:'))
        self.stdout.write('  %7d  admin / staff accounts' % User.objects.filter(is_staff=True).count())
        for label, name in (('stores', 'Store'), ('branches', 'Branch'), ('integrations and API key settings', 'Integration'),
                            ('GST rates and registrations', 'GSTHSNRate'), ('return partner rates', 'ReturnPartnerRate')):
            model = getattr(m, name, None)
            if model is not None:
                self.stdout.write('  %7d  %s' % (model.objects.count(), label))
        if not with_customers:
            self.stdout.write('  %7d  customer accounts (use --customers to remove)' %
                              User.objects.filter(is_staff=False, is_superuser=False).count())

        if not opts['execute']:
            self.stdout.write(self.style.WARNING(
                '\nPREVIEW ONLY - nothing was changed.\n'
                'To delete: take a database backup first, then add\n'
                '  --execute --backup-file <backup> --confirm "%s"' % PHRASE))
            return

        if opts['confirm'] != PHRASE:
            raise CommandError('Refusing to delete: --confirm must be exactly "%s".' % PHRASE)
        backup = opts.get('backup_file')
        if not backup:
            raise CommandError('Refusing to delete: give --backup-file pointing to a fresh database backup.')
        path = Path(backup)
        if not path.is_file():
            raise CommandError('Backup file not found: %s' % backup)
        if path.stat().st_size < 10_000:
            raise CommandError('Backup file is suspiciously small (%d bytes).' % path.stat().st_size)
        if time.time() - path.stat().st_mtime > 24 * 3600:
            raise CommandError('Backup file is older than 24 hours. Make a new one.')

        try:
            with transaction.atomic():
                for label, qs, direct in steps:
                    if direct:
                        qs.delete()
        except ProtectedError as exc:
            raise CommandError('Stopped, nothing was deleted: some records are protected by other data (%s).' % exc)

        self.stdout.write(self.style.SUCCESS(
            '\nDone. Next: python manage.py seed_dryfruits  (creates categories and pack sizes). '
            'Old product photos may remain in the media folder; see the deployment notes.'))
