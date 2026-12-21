import csv
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from .models import (
    Branch,
    BranchStock,
    LoginOTP,
    Order,
    OrderItem,
    Product,
    ProductVariant,
    Store,
    StoreInventory,
    TrackingHistory,
    UserStoreAccess,
)


class StoreDashboardAccessTests(TestCase):
    def setUp(self):
        self.client.defaults['HTTP_HOST'] = 'testserver'
        self.user = User.objects.create_user(
            username='store-a@example.test',
            email='store-a@example.test',
            password='safe-password',
        )
        self.store_a = self.create_store('Store A', 'STORE-A')
        self.store_b = self.create_store('Store B', 'STORE-B')
        self.product_a = Product.objects.create(
            name='Store A product',
            sku='SKU-A',
            brand='Brand A',
        )
        self.product_b = Product.objects.create(
            name='Store B product',
            sku='SKU-B',
            brand='Brand B',
        )
        self.variant_a = ProductVariant.objects.create(
            product=self.product_a,
            sku='SKU-A-RED-8',
            stock=100,
        )
        self.variant_b = ProductVariant.objects.create(
            product=self.product_b,
            sku='SKU-B-BLUE-9',
            stock=200,
        )
        self.order_a = self.create_order(self.store_a, 'ORDER-A', self.product_a, self.variant_a)
        self.order_b = self.create_order(self.store_b, 'ORDER-B', self.product_b, self.variant_b)
        self.access_a = UserStoreAccess.objects.create(
            user=self.user,
            store=self.store_a,
            role=UserStoreAccess.ROLE_MANAGER,
        )
        StoreInventory.objects.create(
            store=self.store_a,
            variant=self.variant_a,
            quantity=12,
            reserved=3,
            damaged=1,
            in_transit=2,
        )
        self.branch = Branch.objects.create(name='Store A branch', store=self.store_a)
        BranchStock.objects.create(branch=self.branch, variant=self.variant_a, stock=5)
        StoreInventory.objects.create(
            store=self.store_b,
            variant=self.variant_b,
            quantity=50,
        )

    @staticmethod
    def create_store(name, store_id):
        return Store.objects.create(
            manager_name=name,
            email=f'{store_id.lower()}@example.test',
            phone='1111111111',
            address=f'{name} address',
            store_id=store_id,
            city='Pune',
            state='Maharashtra',
        )

    def create_order(self, store, order_number, product, variant, status='delivered'):
        order = Order.objects.create(
            user=self.user,
            order_number=order_number,
            total_amount=220,
            assigned_store=store,
            status=status,
            payment_status='completed',
            shipping_address='1 Example Street',
            shipping_city='Pune',
            shipping_state='Maharashtra',
            shipping_zipcode='411001',
        )
        OrderItem.objects.create(
            order=order,
            product=product,
            variant=variant,
            quantity=2,
            price=100,
            mrp=120,
            sku=variant.sku,
            discount_amount=40,
            tax_amount=20,
        )
        return order

    def login(self):
        self.client.force_login(self.user)

    def test_single_store_access_auto_selects_and_filters_pages(self):
        self.login()
        response = self.client.get(reverse('rbac_select_store'))
        self.assertRedirects(response, reverse('rbac_orders'))

        orders = self.client.get(reverse('rbac_orders'))
        self.assertEqual(orders.status_code, 200)
        self.assertContains(orders, 'ORDER-A')
        self.assertNotContains(orders, 'ORDER-B')

        reports = self.client.get(reverse('rbac_reports'))
        self.assertEqual(reports.status_code, 200)
        self.assertContains(reports, 'SKU-A-RED-8')
        self.assertNotContains(reports, 'SKU-B-BLUE-9')
        self.assertEqual(reports.context['sales_total'], 200)

        products = self.client.get(reverse('rbac_products'))
        self.assertEqual(products.status_code, 200)
        self.assertEqual(len(products.context['stock_rows']), 1)
        self.assertEqual(products.context['stock_rows'][0]['quantity'], 17)
        self.assertEqual(products.context['stock_rows'][0]['available'], 11)
        self.assertContains(products, 'Store A product')
        self.assertNotContains(products, 'Store B product')

    def test_store_ids_in_queries_and_other_dashboard_pages_do_not_expand_access(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))
        response = self.client.get(reverse('rbac_reports'), {'store_id': self.store_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'SKU-B-BLUE-9')

        self.assertEqual(self.client.get('/dashboard/stores/').status_code, 403)
        self.assertEqual(self.client.get('/store/inventory/').status_code, 403)
        self.assertEqual(self.client.get('/api/v1/reports/').status_code, 403)

    def test_multi_store_switch_rejects_unassigned_store(self):
        self.login()
        UserStoreAccess.objects.create(
            user=self.user,
            store=self.store_b,
            role=UserStoreAccess.ROLE_USER,
        )
        store_c = self.create_store('Store C', 'STORE-C')
        selector = self.client.get(reverse('rbac_select_store'))
        self.assertEqual(selector.status_code, 200)
        self.assertContains(selector, 'Store A')
        self.assertContains(selector, 'Store B')
        self.assertNotContains(selector, 'Store C')

        response = self.client.post(
            reverse('rbac_select_store'),
            {'store_id': store_c.pk},
        )
        self.assertEqual(response.status_code, 404)

        response = self.client.post(
            reverse('rbac_select_store'),
            {'store_id': self.store_b.pk},
        )
        self.assertRedirects(response, reverse('rbac_orders'))
        orders = self.client.get(reverse('rbac_orders'))
        self.assertContains(orders, 'ORDER-B')
        self.assertNotContains(orders, 'ORDER-A')

    def test_unassigned_user_and_inactive_store_access_are_denied(self):
        self.login()
        self.access_a.is_active = False
        self.access_a.save(update_fields=['is_active'])
        response = self.client.get(reverse('rbac_orders'))
        self.assertEqual(response.status_code, 403)

        self.access_a.is_active = True
        self.access_a.save(update_fields=['is_active'])
        self.store_a.is_active = False
        self.store_a.save(update_fields=['is_active'])
        response = self.client.get(reverse('rbac_select_store'))
        self.assertEqual(response.status_code, 403)

        customer = User.objects.create_user(username='unassigned-customer')
        self.client.force_login(customer)
        self.assertEqual(self.client.get(reverse('rbac_orders')).status_code, 403)

    def test_superuser_can_select_any_active_store(self):
        admin = User.objects.create_superuser(
            username='store-admin',
            email='store-admin@example.test',
            password='safe-password',
        )
        self.client.force_login(admin)
        self.assertEqual(self.client.get('/dashboard/stores/').status_code, 200)
        selector = self.client.get(reverse('rbac_select_store'))
        self.assertEqual(selector.status_code, 200)
        self.assertContains(selector, 'Store A')
        self.assertContains(selector, 'Store B')

        response = self.client.post(
            reverse('rbac_select_store'),
            {'store_id': self.store_b.pk},
        )
        self.assertRedirects(response, reverse('rbac_orders'))
        admin_orders = self.client.get(reverse('rbac_orders'))
        self.assertContains(admin_orders, 'ORDER-B')
        self.assertContains(admin_orders, 'ORDER-A')

    def test_returned_orders_reduce_sales_by_saved_line_amount(self):
        self.create_order(
            self.store_a,
            'ORDER-A-RETURNED',
            self.product_a,
            self.variant_a,
            status='returned',
        )
        self.login()
        self.client.get(reverse('rbac_select_store'))
        response = self.client.get(reverse('rbac_reports'))

        self.assertEqual(response.context['sales_total'], 400)
        self.assertEqual(response.context['return_total'], 200)
        self.assertEqual(response.context['net_sales'], 200)

    def test_sales_and_stock_exports_are_store_scoped(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        csv_response = self.client.get(
            reverse('rbac_sales_export'),
            {'format': 'csv'},
        )
        self.assertEqual(csv_response.status_code, 200)
        sales_rows = list(csv.reader(StringIO(csv_response.content.decode('utf-8'))))
        self.assertIn('SKU-A-RED-8', sales_rows[1])
        self.assertNotIn('SKU-B-BLUE-9', str(sales_rows))
        self.assertIn('Store A', str(sales_rows))

        xlsx_response = self.client.get(
            reverse('rbac_sales_export'),
            {'format': 'xlsx'},
        )
        self.assertEqual(xlsx_response.status_code, 200)
        workbook = load_workbook(filename=BytesIO(xlsx_response.content))
        self.assertTrue(workbook.active.max_row >= 2)
        worksheet_values = list(workbook.active.values)
        self.assertTrue(any('SKU-A-RED-8' in row for row in worksheet_values))
        self.assertFalse(any('SKU-B-BLUE-9' in row for row in worksheet_values))

        stock_response = self.client.get(
            reverse('rbac_stock_export'),
            {'format': 'csv'},
        )
        stock_rows = list(csv.reader(StringIO(stock_response.content.decode('utf-8'))))
        self.assertIn('SKU-A-RED-8', stock_rows[1])
        self.assertNotIn('SKU-B-BLUE-9', str(stock_rows))
        self.assertIn('17', stock_rows[1])
        self.assertIn('11', stock_rows[1])

        stock_xlsx = self.client.get(
            reverse('rbac_stock_export'),
            {'format': 'xlsx'},
        )
        stock_workbook = load_workbook(filename=BytesIO(stock_xlsx.content))
        stock_values = list(stock_workbook.active.values)
        self.assertTrue(any('SKU-A-RED-8' in row for row in stock_values))
        self.assertFalse(any('SKU-B-BLUE-9' in row for row in stock_values))

    def test_report_date_validation_and_legacy_dashboard_login(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))
        response = self.client.get(
            reverse('rbac_sales_export'),
            {'start_date': '2026-10-20', 'end_date': '2026-10-01'},
        )
        self.assertEqual(response.status_code, 400)

        self.client.logout()
        response = self.client.post(reverse('login'), {
            'email': self.user.email,
            'password': 'safe-password',
        })
        self.assertRedirects(
            response,
            reverse('rbac_select_store'),
            fetch_redirect_response=False,
        )

    def test_otp_login_redirects_store_accounts_to_store_selection(self):
        LoginOTP.objects.create(email=self.user.email, otp='123456')
        session = self.client.session
        session['otp_email'] = self.user.email
        session.save()

        response = self.client.post(reverse('verify_otp_login'), {'otp': '123456'})

        self.assertRedirects(
            response,
            reverse('rbac_select_store'),
            fetch_redirect_response=False,
        )

    def test_store_can_process_own_order_without_deducting_stock_again(self):
        order = self.create_order(
            self.store_a,
            'ORDER-A-PROCESS',
            self.product_a,
            self.variant_a,
            status='allocated',
        )
        order.allocated_at = timezone.now()
        order.save(update_fields=['allocated_at'])
        self.login()
        self.client.get(reverse('rbac_select_store'))

        self.variant_a.refresh_from_db()
        stock_before = self.variant_a.stock

        response = self.client.post(
            reverse('rbac_order_status', args=[order.pk]),
            {'order_id': order.pk, 'status': 'processing', 'status_filter': 'all'},
        )

        self.assertRedirects(response, reverse('rbac_orders'))
        order.refresh_from_db()
        self.variant_a.refresh_from_db()
        self.assertEqual(order.status, 'processing')
        self.assertEqual(self.variant_a.stock, stock_before)
        self.assertTrue(
            TrackingHistory.objects.filter(order=order, status='processing').exists()
        )

    def test_store_cannot_cancel_or_return_own_order(self):
        order = self.create_order(
            self.store_a,
            'ORDER-A-CANCEL',
            self.product_a,
            self.variant_a,
            status='allocated',
        )
        order.allocated_at = timezone.now()
        order.save(update_fields=['allocated_at'])
        self.login()
        self.client.get(reverse('rbac_select_store'))

        for blocked_status in ('cancelled', 'returned'):
            response = self.client.post(
                reverse('rbac_order_status', args=[order.pk]),
                {'order_id': order.pk, 'status': blocked_status},
            )
            self.assertRedirects(response, reverse('rbac_orders'))
            order.refresh_from_db()
            self.assertEqual(order.status, 'allocated')

        self.assertFalse(TrackingHistory.objects.filter(order=order).exists())

    def test_store_cannot_process_order_before_allocation(self):
        order = self.create_order(
            self.store_a,
            'ORDER-A-UNALLOCATED',
            self.product_a,
            self.variant_a,
            status='pending',
        )
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_status', args=[order.pk]),
            {'order_id': order.pk, 'status': 'processing'},
        )

        self.assertRedirects(response, reverse('rbac_orders'))
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')
        self.assertFalse(TrackingHistory.objects.filter(order=order).exists())

    def test_store_cannot_process_another_stores_order(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_status', args=[self.order_b.pk]),
            {'order_id': self.order_b.pk, 'status': 'processing'},
        )

        self.assertEqual(response.status_code, 404)
        self.order_b.refresh_from_db()
        self.assertEqual(self.order_b.status, 'delivered')

    def test_store_inventory_is_view_only(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.get(reverse('rbac_products'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Inventory is view-only')
        self.assertNotContains(response, 'Set store qty')
        self.assertNotContains(response, 'Set store quantity')

        inventory = StoreInventory.objects.get(store=self.store_a, variant=self.variant_a)
        self.assertEqual(inventory.quantity, 12)
        self.variant_a.refresh_from_db()
        stock_before = self.variant_a.stock

        response = self.client.post(
            '/dashboard/products/stock-adjust/',
            {'variant_id': self.variant_a.pk, 'quantity': 20},
        )
        self.assertEqual(response.status_code, 403)

        inventory.refresh_from_db()
        self.variant_a.refresh_from_db()
        self.assertEqual(inventory.quantity, 12)
        self.assertEqual(self.variant_a.stock, stock_before)

        legacy = self.client.get('/store/inventory/')
        self.assertEqual(legacy.status_code, 403)

    def test_store_order_detail_is_scoped_to_own_store(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.get(reverse('rbac_order_detail', args=[self.order_a.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ORDER-A')
        self.assertContains(response, 'Store A address')
        self.assertNotContains(response, 'Cancel Shipment')

        response = self.client.get(reverse('rbac_order_detail', args=[self.order_b.pk]))
        self.assertEqual(response.status_code, 404)

    @patch('store.rbac_dashboard_views.process_shipment')
    def test_store_can_book_own_order_in_shiprocket(self, process_shipment):
        order = self.create_order(
            self.store_a,
            'ORDER-A-SHIP',
            self.product_a,
            self.variant_a,
            status='allocated',
        )
        order.allocated_at = timezone.now()
        order.save(update_fields=['allocated_at'])

        def fake_process(shipment_order):
            shipment_order.shiprocket_order_id = 'SR-1'
            shipment_order.shipment_id = 'SHIP-1'
            shipment_order.awb_code = 'AWB-1'
            shipment_order.courier_name = 'Low Cost Express'
            shipment_order.save(update_fields=[
                'shiprocket_order_id', 'shipment_id', 'awb_code', 'courier_name',
            ])
            return True

        process_shipment.side_effect = fake_process
        self.login()
        self.client.get(reverse('rbac_select_store'))
        self.variant_a.refresh_from_db()
        stock_before = self.variant_a.stock

        response = self.client.post(
            reverse('rbac_order_create_shipment', args=[order.pk]),
        )

        self.assertRedirects(response, reverse('rbac_order_detail', args=[order.pk]))
        process_shipment.assert_called_once()
        self.assertEqual(
            process_shipment.call_args[0][0].assigned_store_id,
            self.store_a.pk,
        )
        order.refresh_from_db()
        self.assertEqual(order.status, 'packed')
        self.assertEqual(order.awb_code, 'AWB-1')
        self.assertTrue(
            TrackingHistory.objects.filter(order=order, status='packed').exists()
        )
        self.variant_a.refresh_from_db()
        self.assertEqual(self.variant_a.stock, stock_before)

    @patch('store.rbac_dashboard_views.process_shipment')
    def test_store_cannot_book_another_stores_order_in_shiprocket(self, process_shipment):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_create_shipment', args=[self.order_b.pk]),
        )

        self.assertEqual(response.status_code, 404)
        process_shipment.assert_not_called()
        self.order_b.refresh_from_db()
        self.assertEqual(self.order_b.status, 'delivered')

    @patch('store.rbac_dashboard_views.process_shipment')
    def test_store_cannot_book_unallocated_order_in_shiprocket(self, process_shipment):
        order = self.create_order(
            self.store_a,
            'ORDER-A-UNALLOCATED-SHIP',
            self.product_a,
            self.variant_a,
            status='pending',
        )
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_create_shipment', args=[order.pk]),
        )

        self.assertRedirects(response, reverse('rbac_order_detail', args=[order.pk]))
        process_shipment.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')
        self.assertFalse(TrackingHistory.objects.filter(order=order).exists())

    @patch('store.rbac_dashboard_views.process_shipment')
    def test_store_can_retry_waiting_shipment(self, process_shipment):
        order = self.create_order(
            self.store_a,
            'ORDER-A-RETRY',
            self.product_a,
            self.variant_a,
            status='packed',
        )
        order.allocated_at = timezone.now()
        order.shiprocket_order_id = 'SR-2'
        order.shipment_id = 'SHIP-2'
        order.save(update_fields=['allocated_at', 'shiprocket_order_id', 'shipment_id'])

        def fake_process(shipment_order):
            shipment_order.awb_code = 'AWB-2'
            shipment_order.courier_name = 'Low Cost Express'
            shipment_order.save(update_fields=['awb_code', 'courier_name'])
            return True

        process_shipment.side_effect = fake_process
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_retry_shipment', args=[order.pk]),
        )

        self.assertRedirects(response, reverse('rbac_order_detail', args=[order.pk]))
        process_shipment.assert_called_once()
        order.refresh_from_db()
        self.assertEqual(order.awb_code, 'AWB-2')
        self.assertEqual(order.status, 'packed')

    @patch('store.rbac_dashboard_views.sync_tracking_status')
    def test_store_can_sync_own_order_tracking(self, sync_tracking_status):
        sync_tracking_status.return_value = {'data': {'shipment_status': 'IN_TRANSIT'}}
        self.order_a.awb_code = 'AWB-A'
        self.order_a.save(update_fields=['awb_code'])
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            reverse('rbac_order_sync_tracking', args=[self.order_a.pk]),
        )

        self.assertRedirects(response, reverse('rbac_order_detail', args=[self.order_a.pk]))
        sync_tracking_status.assert_called_once()

    def test_store_cannot_access_cancellation_routes(self):
        self.login()
        self.client.get(reverse('rbac_select_store'))

        response = self.client.post(
            f'/dashboard/orders/{self.order_a.pk}/cancel-reallocate/',
        )
        self.assertEqual(response.status_code, 403)

        response = self.client.post(
            f'/dashboard/orders/{self.order_a.pk}/cancel/',
        )
        self.assertEqual(response.status_code, 403)

        response = self.client.get(
            reverse('rbac_order_detail', args=[self.order_a.pk]),
        )
        self.assertNotContains(response, 'Cancel Shipment')
        self.assertNotContains(response, 'Reallocate')
        self.order_a.refresh_from_db()
        self.assertEqual(self.order_a.status, 'delivered')


class StoreAccessDataMigrationTests(TransactionTestCase):
    migrate_from = [('store', '0036_gstinvoice_billing_state')]
    migrate_to = [('store', '0037_user_store_access')]

    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        UserModel = old_apps.get_model('auth', 'User')
        StoreModel = old_apps.get_model('store', 'Store')
        ProductModel = old_apps.get_model('store', 'Product')
        OrderModel = old_apps.get_model('store', 'Order')

        user = UserModel.objects.create(username='legacy-store-manager', password='!')
        store = StoreModel.objects.create(
            user_id=user.pk,
            manager_name='Legacy Store',
            email='legacy-store@example.test',
            phone='1111111111',
            address='Existing store address',
            store_id='LEGACY-STORE',
        )
        product = ProductModel.objects.create(
            name='Existing product',
            slug='existing-product',
        )
        order = OrderModel.objects.create(
            user_id=user.pk,
            order_number='EXISTING-ORDER',
            total_amount=10,
            assigned_store_id=store.pk,
            shipping_address='Existing customer address',
            shipping_city='Pune',
            shipping_state='Maharashtra',
            shipping_zipcode='411001',
        )
        self.store_pk = store.pk
        self.product_pk = product.pk
        self.order_pk = order.pk
        self.user_pk = user.pk

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        self.apps = executor.loader.project_state(self.migrate_to).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_business_records_survive_and_legacy_user_is_mapped(self):
        StoreModel = self.apps.get_model('store', 'Store')
        ProductModel = self.apps.get_model('store', 'Product')
        OrderModel = self.apps.get_model('store', 'Order')
        AccessModel = self.apps.get_model('store', 'UserStoreAccess')

        store = StoreModel.objects.get(pk=self.store_pk)
        self.assertEqual(ProductModel.objects.get(pk=self.product_pk).name, 'Existing product')
        order = OrderModel.objects.get(pk=self.order_pk)
        self.assertEqual(order.order_number, 'EXISTING-ORDER')
        self.assertEqual(order.assigned_store_id, self.store_pk)

        access = AccessModel.objects.get(user_id=self.user_pk, store_id=self.store_pk)
        self.assertEqual(access.role, 'store_manager')
        self.assertTrue(access.is_active)
        self.assertEqual(store.user_id, self.user_pk)
