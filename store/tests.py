import json
from decimal import Decimal

from django.test import TestCase, Client, RequestFactory
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.contrib.auth.models import User
from django.utils import timezone
from types import SimpleNamespace
from unittest.mock import patch
from io import BytesIO
from .services import cashfree as cashfree_service
from .models import (
    Product, Category, MainCategory, SubCategory, ProductVariant, Store,
    StoreInventory, Cart, Order, OrderItem, Branch, BranchStock,
    GSTHSNRate, SellerGSTRegistration, GSTInvoice, GSTCreditNote,
    NewsletterSubscriber, TrackingHistory,
)

class WatchStoreTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            password='testpass123',
            first_name='Test',
            last_name='User'
        )
        
        self.category = Category.objects.create(
            name='Luxury Watches',
            description='Premium luxury watches'
        )
        
        self.product = Product.objects.create(
            name='Test Watch',
            description='Test description',
            price=299.99,
            brand='rolex',
            category=self.category,
            stock=10,
            is_active=True
        )
    
    def test_home_page(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'store/index.html')

    def test_new_arrivals_use_product_detail_urls(self):
        self.product.category_type = 'footwear'
        self.product.save(update_fields=['category_type'])

        api_response = self.client.get(reverse('new_arrivals_api'), {'category': 'footwear'})
        self.assertEqual(api_response.status_code, 200)
        product_data = api_response.json()['products'][0]
        self.assertEqual(product_data['url'], reverse('product_detail', args=[self.product.id]))

        home_response = self.client.get(reverse('home'))
        self.assertContains(
            home_response,
            f'data-product-url="{reverse("product_detail", args=[self.product.id])}"',
        )

    def test_newsletter_subscription_is_saved_and_duplicate_is_idempotent(self):
        response = self.client.post(reverse('newsletter_subscribe'), {
            'email': '  TAB.Fan@Example.com ',
            'consent': 'yes',
        })
        self.assertRedirects(response, reverse('home'))
        subscriber = NewsletterSubscriber.objects.get()
        self.assertEqual(subscriber.email, 'tab.fan@example.com')
        self.assertTrue(subscriber.is_active)

        response = self.client.post(reverse('newsletter_subscribe'), {
            'email': 'tab.fan@example.com',
            'consent': 'yes',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertEqual(NewsletterSubscriber.objects.count(), 1)

    def test_newsletter_subscription_rejects_invalid_email_and_get(self):
        response = self.client.post(reverse('newsletter_subscribe'), {
            'email': 'not-an-email',
            'consent': 'yes',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertFalse(NewsletterSubscriber.objects.exists())
        response = self.client.post(reverse('newsletter_subscribe'), {
            'email': 'valid@example.com',
        })
        self.assertRedirects(response, reverse('home'))
        self.assertFalse(NewsletterSubscriber.objects.exists())
        self.assertEqual(
            self.client.get(reverse('newsletter_subscribe')).status_code,
            405,
        )

    def test_product_cards_use_image_url_fields(self):
        self.product.image_url_1 = 'https://example.com/card-image.jpg'
        self.product.save(update_fields=['image_url_1'])

        for url_name in ('home', 'product_list'):
            with self.subTest(page=url_name):
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'https://example.com/card-image.jpg')
                self.assertContains(response, 'na-product-card')
                self.assertContains(response, 'na-quick-add')
    
    def test_product_list(self):
        response = self.client.get(reverse('product_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Test Watch')
    
    def test_user_login(self):
        response = self.client.post(reverse('login'), {
            'email': 'test@example.com',
            'password': 'testpass123'
        })
        self.assertEqual(response.status_code, 302)  # Redirect after login
    
    def test_product_creation(self):
        self.assertEqual(str(self.product), 'Test Watch')
        self.assertTrue(self.product.is_active)

    def test_admin_product_list_uses_store_and_branch_stock_totals(self):
        admin_user = User.objects.create_user(
            username='products-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)
        store = Store.objects.create(
            manager_name='Products Store',
            email='products-store@example.com',
            phone='1111111111',
            address='Store address',
            store_id='PRODUCTS-STORE',
        )
        branch = Branch.objects.create(name='Products Branch', store=store)
        inventory_variant = ProductVariant.objects.create(
            product=self.product,
            sku='PRODUCTS-STOCK-1',
            stock=80,
        )
        StoreInventory.objects.create(
            store=store,
            variant=inventory_variant,
            quantity=5,
        )
        BranchStock.objects.create(
            branch=branch,
            variant=inventory_variant,
            stock=3,
        )
        ProductVariant.objects.filter(pk=inventory_variant.pk).update(stock=80)
        ProductVariant.objects.create(
            product=self.product,
            sku='PRODUCTS-STOCK-2',
            stock=4,
        )
        legacy_product = Product.objects.create(
            name='Legacy Stock Watch',
            stock=9,
        )

        response = self.client.get(reverse('adm_product_list'))

        self.assertEqual(response.status_code, 200)
        product_stock = {
            item['id']: item['total_stock']
            for item in response.context['products']
        }
        self.assertEqual(product_stock[self.product.id], 12)
        self.assertEqual(product_stock[legacy_product.id], 9)

    def test_admin_online_store_drawer_links_to_website_content(self):
        admin_user = User.objects.create_user(
            username='store-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)

        response = self.client.get(reverse('adm_website_content'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Online Store')
        self.assertContains(response, 'Static Pages')
        self.assertContains(response, 'fa-blog')
        website_url = reverse('adm_website_content')
        self.assertEqual(response.content.decode().count(f'href="{website_url}"'), 3)

    def test_store_inventory_lists_all_variants_with_store_specific_stock(self):
        admin_user = User.objects.create_user(
            username='inventory-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)
        store = Store.objects.create(
            manager_name='Inventory Store',
            email='inventory-store@example.com',
            phone='1111111111',
            address='Store address',
            store_id='INVENTORY-STORE',
        )
        other_store = Store.objects.create(
            manager_name='Other Inventory Store',
            email='other-inventory-store@example.com',
            phone='2222222222',
            address='Other store address',
            store_id='OTHER-INVENTORY-STORE',
        )
        stocked_variant = ProductVariant.objects.create(
            product=self.product,
            sku='STORE-STOCKED-1',
            stock=10,
        )
        unstocked_variant = ProductVariant.objects.create(
            product=self.product,
            sku='STORE-UNSTOCKED-1',
            stock=11,
        )
        StoreInventory.objects.create(store=store, variant=stocked_variant, quantity=3)
        StoreInventory.objects.create(store=other_store, variant=stocked_variant, quantity=8)
        stocked_variant.refresh_from_db()
        self.assertEqual(stocked_variant.stock, 11)

        url = reverse('adm_store_inventory', args=[store.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        quantities = {
            variant.sku: variant.store_quantity
            for variant in response.context['inventory']
        }
        self.assertEqual(quantities, {
            'STORE-STOCKED-1': 3,
            'STORE-UNSTOCKED-1': 0,
        })
        self.assertContains(response, 'STORE-STOCKED-1')
        self.assertContains(response, 'STORE-UNSTOCKED-1')

        response = self.client.post(url, {
            'variant_id': unstocked_variant.id,
            'quantity': 6,
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            StoreInventory.objects.get(store=store, variant=unstocked_variant).quantity,
            6,
        )
        unstocked_variant.refresh_from_db()
        self.assertEqual(unstocked_variant.stock, 6)

    def test_order_allocation_updates_inventory_mirror_and_does_not_issue_unavailable_stock(self):
        from .allocation import allocate_order_to_store

        store = Store.objects.create(
            manager_name='Allocation Store',
            email='allocation-store@example.com',
            phone='3333333333',
            address='Allocation store address',
            store_id='ALLOCATION-STORE',
        )
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='ALLOCATION-STOCK-1',
            stock=5,
        )
        inventory = StoreInventory.objects.create(
            store=store,
            variant=variant,
            quantity=5,
        )
        first_order = Order.objects.create(
            user=self.user,
            order_number='ORD-ALLOC-STOCK-1',
            total_amount=20,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=first_order,
            product=self.product,
            variant=variant,
            quantity=2,
            price=10,
        )

        allocated_store, can_fulfill = allocate_order_to_store(first_order, store)

        self.assertEqual(allocated_store, store)
        self.assertTrue(can_fulfill)
        inventory.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(inventory.quantity, 3)
        self.assertEqual(variant.stock, 3)
        self.assertEqual(allocate_order_to_store(first_order, store), (store, True))
        inventory.refresh_from_db()
        self.assertEqual(inventory.quantity, 3)

        inventory.reserved = 1
        inventory.save(update_fields=['reserved'])
        second_order = Order.objects.create(
            user=self.user,
            order_number='ORD-ALLOC-STOCK-2',
            total_amount=30,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=second_order,
            product=self.product,
            variant=variant,
            quantity=3,
            price=10,
        )

        allocated_store, can_fulfill = allocate_order_to_store(second_order, store)

        self.assertIsNone(allocated_store)
        self.assertFalse(can_fulfill)
        inventory.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(inventory.quantity, 3)
        self.assertEqual(variant.stock, 3)
        from .allocation import get_total_store_inventory
        self.assertEqual(get_total_store_inventory(variant), 2)
        second_order.refresh_from_db()
        self.assertTrue(second_order.is_backorder)
        self.assertIsNone(second_order.assigned_store_id)
        self.assertIsNone(second_order.allocated_at)

    def test_allocation_uses_variant_stock_when_no_inventory_rows_exist(self):
        from .allocation import allocate_order_to_store

        store = Store.objects.create(
            manager_name='Unmapped Stock Store',
            email='unmapped-stock-store@example.com',
            phone='4444444444',
            address='Unmapped stock store address',
            store_id='UNMAPPED-STOCK-STORE',
        )
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='UNMAPPED-STOCK-1',
            stock=1,
        )
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-UNMAPPED-STOCK',
            total_amount=10,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            is_backorder=True,
            payment_status='completed',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=1,
            price=10,
        )
        self.assertFalse(StoreInventory.objects.filter(variant=variant).exists())

        allocated_store, can_fulfill = allocate_order_to_store(order)

        self.assertEqual(allocated_store, store)
        self.assertTrue(can_fulfill)
        inventory = StoreInventory.objects.get(store=store, variant=variant)
        self.assertEqual(inventory.quantity, 0)
        order.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(order.assigned_store, store)
        self.assertEqual(order.status, 'allocated')
        self.assertFalse(order.is_backorder)
        self.assertIsNotNone(order.allocated_at)
        self.assertEqual(variant.stock, 0)

    def test_mapped_branch_stock_is_added_to_store_inventory_views_and_variant_mirror(self):
        from .allocation import get_total_store_inventory
        from .views import get_variants_store_stock_batch

        admin_user = User.objects.create_user(
            username='branch-inventory-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)
        store = Store.objects.create(
            manager_name='Mapped Inventory Store',
            email='mapped-inventory-store@example.com',
            phone='5555555555',
            address='Mapped store address',
            store_id='MAPPED-INVENTORY-STORE',
        )
        branch = Branch.objects.create(name='Mapped Inventory Branch', store=store)
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='MAPPED-BRANCH-STOCK',
        )
        BranchStock.objects.create(branch=branch, variant=variant, stock=4)

        inventory = StoreInventory.objects.get(store=store, variant=variant)
        variant.refresh_from_db()
        self.assertEqual(inventory.quantity, 0)
        self.assertEqual(variant.stock, 4)
        self.assertEqual(get_total_store_inventory(variant), 4)
        self.assertEqual(get_variants_store_stock_batch([variant])[variant.id], 4)

        response = self.client.get(reverse('adm_store_inventory', args=[store.id]))
        self.assertEqual(response.status_code, 200)
        row = next(item for item in response.context['inventory'] if item.pk == variant.pk)
        self.assertEqual(row.branch_quantity, 4)
        self.assertEqual(row.total_quantity, 4)

        manager = User.objects.create_user(
            username='mapped-inventory-manager',
            password='testpass123',
        )
        store.user = manager
        store.save(update_fields=['user'])
        self.client.force_login(manager)
        response = self.client.get(reverse('store_dashboard_inventory'))
        self.assertEqual(response.status_code, 403)

        self.client.force_login(admin_user)
        response = self.client.get(
            reverse('api_store_inventory_by_store', args=[store.id]),
        )
        self.assertEqual(response.status_code, 200)
        api_row = next(item for item in response.json() if item['variant'] == variant.id)
        self.assertEqual(api_row['branch_quantity'], 4)
        self.assertEqual(api_row['total_quantity'], 4)

    def test_branch_stock_can_fulfill_store_order_allocation(self):
        from .allocation import allocate_order_to_store

        store = Store.objects.create(
            manager_name='Branch Allocation Store',
            email='branch-allocation-store@example.com',
            phone='6666666666',
            address='Branch allocation address',
            store_id='BRANCH-ALLOCATION-STORE',
        )
        branch = Branch.objects.create(name='Allocation Branch', store=store)
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='BRANCH-ALLOCATED-STOCK',
        )
        branch_stock = BranchStock.objects.create(
            branch=branch,
            variant=variant,
            stock=4,
        )
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-BRANCH-ALLOC-1',
            total_amount=30,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=3,
            price=10,
        )

        allocated_store, can_fulfill = allocate_order_to_store(order, store)

        self.assertEqual(allocated_store, store)
        self.assertTrue(can_fulfill)
        branch_stock.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(branch_stock.stock, 1)
        self.assertEqual(variant.stock, 1)

    def test_find_best_store_uses_inventory_and_location_ranking(self):
        from .allocation import find_best_store_for_order

        variant = ProductVariant.objects.create(
            product=self.product,
            sku='RANKING-VARIANT',
        )

        def make_store(store_id, city, pincode, quantity):
            store = Store.objects.create(
                manager_name=store_id,
                email=f'{store_id.lower()}@example.com',
                phone='7777777777',
                address=f'{store_id} address',
                store_id=store_id,
                city=city,
                state='Maharashtra',
                pincode=pincode,
            )
            StoreInventory.objects.create(
                store=store,
                variant=variant,
                quantity=quantity,
            )
            return store

        near_store = make_store('NEAR-STORE', 'Mumbai', '400001', 1)
        make_store('FAR-STORE', 'Pune', '411001', 1)
        make_store('EMPTY-STORE', 'Mumbai', '400001', 0)

        order = Order.objects.create(
            user=self.user,
            order_number='ORD-STORE-RANKING',
            total_amount=10,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=1,
            price=10,
        )

        self.assertEqual(find_best_store_for_order(order), (near_store, True))

    def test_allocation_rechecks_provisional_store_before_booking(self):
        from .allocation import allocate_order_to_store

        variant = ProductVariant.objects.create(
            product=self.product,
            sku='RECHECK-VARIANT',
        )

        def make_store(store_id, city, pincode, quantity):
            store = Store.objects.create(
                manager_name=store_id,
                email=f'{store_id.lower()}@example.com',
                phone='8888888888',
                address=f'{store_id} address',
                store_id=store_id,
                city=city,
                state='Maharashtra',
                pincode=pincode,
            )
            inventory = StoreInventory.objects.create(
                store=store,
                variant=variant,
                quantity=quantity,
            )
            return store, inventory

        empty_store, _ = make_store('PROVISIONAL-STORE', 'Mumbai', '400001', 0)
        stocked_store, stocked_inventory = make_store(
            'RANKED-STORE', 'Pune', '411001', 2
        )

        order = Order.objects.create(
            user=self.user,
            order_number='ORD-RECHECK-STORE',
            total_amount=10,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            assigned_store=empty_store,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=1,
            price=10,
        )

        allocated_store, can_fulfill = allocate_order_to_store(order)

        self.assertEqual(allocated_store, stocked_store)
        self.assertTrue(can_fulfill)
        stocked_inventory.refresh_from_db()
        self.assertEqual(stocked_inventory.quantity, 1)
        order.refresh_from_db()
        self.assertEqual(order.assigned_store_id, stocked_store.id)
        self.assertEqual(order.status, 'allocated')
        self.assertFalse(order.is_backorder)

    def _make_reassign_fixture(self):
        admin_user = User.objects.create_user(
            username='reassign-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='REASSIGN-STOCK-VARIANT',
        )
        empty_store = Store.objects.create(
            manager_name='Empty Reassign Store',
            email='empty-reassign@example.com',
            phone='9999999991',
            address='Empty reassign address',
            store_id='EMPTY-REASSIGN-STORE',
            city='Mumbai',
            state='Maharashtra',
            pincode='400001',
        )
        stocked_store = Store.objects.create(
            manager_name='Stocked Reassign Store',
            email='stocked-reassign@example.com',
            phone='9999999992',
            address='Stocked reassign address',
            store_id='STOCKED-REASSIGN-STORE',
            city='Pune',
            state='Maharashtra',
            pincode='411001',
        )
        empty_inventory = StoreInventory.objects.create(
            store=empty_store,
            variant=variant,
            quantity=0,
        )
        stocked_inventory = StoreInventory.objects.create(
            store=stocked_store,
            variant=variant,
            quantity=4,
        )
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-REASSIGN-FALLBACK',
            total_amount=10,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            payment_status='completed',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=2,
            price=5,
        )
        return {
            'admin_user': admin_user,
            'variant': variant,
            'empty_store': empty_store,
            'stocked_store': stocked_store,
            'empty_inventory': empty_inventory,
            'stocked_inventory': stocked_inventory,
            'order': order,
        }

    def test_reassign_falls_back_to_store_that_has_stock(self):
        fixture = self._make_reassign_fixture()
        order = fixture['order']
        empty_store = fixture['empty_store']
        stocked_store = fixture['stocked_store']
        stocked_inventory = fixture['stocked_inventory']

        response = self.client.post(
            reverse('adm_reassign_order', args=[order.id]),
            {'store_id': empty_store.id},
        )

        self.assertRedirects(
            response, reverse('adm_order_detail', args=[order.id])
        )
        order.refresh_from_db()
        stocked_inventory.refresh_from_db()
        self.assertEqual(order.assigned_store_id, stocked_store.id)
        self.assertEqual(order.status, 'allocated')
        self.assertFalse(order.is_backorder)
        self.assertEqual(stocked_inventory.quantity, 2)

    def test_reassign_honours_selected_store_when_it_has_stock(self):
        fixture = self._make_reassign_fixture()
        order = fixture['order']
        empty_store = fixture['empty_store']
        stocked_store = fixture['stocked_store']
        stocked_inventory = fixture['stocked_inventory']
        StoreInventory.objects.filter(
            store=stocked_store, variant=fixture['variant']
        ).update(quantity=0)
        StoreInventory.objects.filter(
            store=empty_store, variant=fixture['variant']
        ).update(quantity=4)
        empty_store.refresh_from_db()
        stocked_inventory.refresh_from_db()

        response = self.client.post(
            reverse('adm_reassign_order', args=[order.id]),
            {'store_id': empty_store.id},
        )

        self.assertRedirects(
            response, reverse('adm_order_detail', args=[order.id])
        )
        order.refresh_from_db()
        self.assertEqual(order.assigned_store_id, empty_store.id)
        self.assertEqual(order.status, 'allocated')
        self.assertEqual(
            StoreInventory.objects.get(
                store=empty_store, variant=fixture['variant']
            ).quantity,
            2,
        )

    def test_reassign_leaves_order_unassigned_when_no_store_has_stock(self):
        fixture = self._make_reassign_fixture()
        order = fixture['order']
        empty_store = fixture['empty_store']
        stocked_store = fixture['stocked_store']
        StoreInventory.objects.filter(
            store=stocked_store, variant=fixture['variant']
        ).update(quantity=0)
        # Clear the shared catalog mirror too, otherwise it can be used as a
        # fallback when no mapped inventory is available.
        fixture['variant'].stock = 0
        fixture['variant'].save(update_fields=['stock'])

        response = self.client.post(
            reverse('adm_reassign_order', args=[order.id]),
            {'store_id': empty_store.id},
        )

        self.assertRedirects(
            response, reverse('adm_order_detail', args=[order.id])
        )
        order.refresh_from_db()
        self.assertIsNone(order.assigned_store_id)
        self.assertIsNone(order.allocated_at)
        self.assertTrue(order.is_backorder)
        self.assertEqual(order.status, 'pending')

    def test_reassign_page_shows_store_availability(self):
        fixture = self._make_reassign_fixture()
        order = fixture['order']

        response = self.client.get(
            reverse('adm_reassign_order', args=[order.id])
        )

        self.assertEqual(response.status_code, 200)
        availability = {
            entry['store'].id: entry
            for entry in response.context['store_availability']
        }
        self.assertFalse(availability[fixture['empty_store'].id]['can_fulfill'])
        self.assertTrue(availability[fixture['stocked_store'].id]['can_fulfill'])
        self.assertEqual(
            availability[fixture['stocked_store'].id]['shortfalls'][
                fixture['variant'].id
            ],
            0,
        )
        self.assertContains(response, 'insufficient stock')
        self.assertContains(response, 'stock available')

    def test_branch_inventory_admin_can_map_and_unmap_branch(self):
        admin_user = User.objects.create_user(
            username='branch-mapping-admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(admin_user)
        store = Store.objects.create(
            manager_name='Branch Mapping Store',
            email='branch-mapping-store@example.com',
            phone='7777777777',
            address='Branch mapping address',
            store_id='BRANCH-MAPPING-STORE',
        )
        branch = Branch.objects.create(name='Branch Mapping Location')
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='BRANCH-MAPPING-STOCK',
            stock=9,
        )
        BranchStock.objects.create(branch=branch, variant=variant, stock=5)
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 9)
        url = reverse('admin_branch_inventory')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Map Branches to Stores')

        response = self.client.post(url, {
            'action': 'map_branch',
            'branch_id': branch.pk,
            'store_id': store.pk,
        })

        self.assertEqual(response.status_code, 302)
        branch.refresh_from_db()
        self.assertEqual(branch.store, store)
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 5)
        self.assertEqual(
            self.client.post(url, {
                'action': 'map_branch',
                'branch_id': branch.pk,
                'store_id': '',
            }).status_code,
            302,
        )
        branch.refresh_from_db()
        self.assertIsNone(branch.store_id)
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 0)

    def test_product_detail_recommends_category_then_gender_products(self):
        self.product.gender = 'men'
        main_category = MainCategory.objects.create(name='Sportswear')
        sub_category = SubCategory.objects.create(
            name='Running Shoes',
            main_category=main_category,
        )
        self.product.sub_category = sub_category
        self.product.save(update_fields=['gender', 'sub_category'])
        category_product = Product.objects.create(
            name='Category Match',
            sub_category=sub_category,
            price=300,
            mrp=300,
            brand='Legacy Brand',
            gender='women',
            is_active=True,
        )
        ProductVariant.objects.create(
            product=category_product,
            sku='CATEGORY-MATCH-1',
            price=250,
            mrp=300,
            stock=2,
        )
        legacy_category_product = Product.objects.create(
            name='Legacy Category Match',
            category=self.category,
            price=350,
            mrp=350,
            gender='women',
            is_active=True,
        )
        gender_product = Product.objects.create(
            name='Gender Match',
            category=Category.objects.create(name='Other Category'),
            price=400,
            mrp=400,
            gender='men',
            is_active=True,
        )
        unrelated_product = Product.objects.create(
            name='Unrelated Product',
            category=Category.objects.create(name='Unrelated Category'),
            price=500,
            mrp=500,
            gender='women',
            is_active=True,
        )

        response = self.client.get(reverse('product_detail', args=[self.product.id]))

        self.assertEqual(response.status_code, 200)
        related_ids = [item.id for item in response.context['related_products']]
        self.assertEqual(set(related_ids[:2]), {
            category_product.id,
            legacy_category_product.id,
        })
        self.assertEqual(related_ids[2:], [gender_product.id])
        self.assertContains(response, 'You Might Also Like')
        self.assertContains(response, 'ph-product-card')
        self.assertContains(response, f'data-product-id="{category_product.id}"')
        self.assertContains(response, f'data-product-id="{legacy_category_product.id}"')
        self.assertContains(response, f'data-product-id="{gender_product.id}"')
        self.assertContains(response, 'Legacy Brand')
        self.assertContains(response, '₹250')
        self.assertNotContains(response, f'data-product-id="{unrelated_product.id}"')

    def test_product_detail_prioritizes_gender_before_broad_category_matches(self):
        main_category = MainCategory.objects.create(name='Clothing')
        current_subcategory = SubCategory.objects.create(
            name='Shirts',
            main_category=main_category,
        )
        broad_subcategory = SubCategory.objects.create(
            name='Jackets',
            main_category=main_category,
        )
        self.product.gender = 'women'
        self.product.sub_category = current_subcategory
        self.product.save(update_fields=['gender', 'sub_category'])
        broad_category_match = Product.objects.create(
            name='Different Subcategory',
            sub_category=broad_subcategory,
            price=200,
            mrp=200,
            gender='men',
            is_active=True,
        )
        gender_match = Product.objects.create(
            name='Same Gender',
            category=Category.objects.create(name='Other Category'),
            price=250,
            mrp=250,
            gender='women',
            is_active=True,
        )

        response = self.client.get(reverse('product_detail', args=[self.product.id]))

        self.assertEqual(response.status_code, 200)
        related_ids = [item.id for item in response.context['related_products']]
        self.assertEqual(related_ids[:2], [gender_match.id, broad_category_match.id])

    def test_explicit_discount_is_not_applied_twice_to_sale_price(self):
        from decimal import Decimal
        from .models import get_product_price_details

        self.product.price = Decimal('80.00')
        self.product.mrp = Decimal('100.00')
        self.product.save()

        self.assertEqual(
            get_product_price_details(self.product),
            (Decimal('100.00'), Decimal('80.00')),
        )

    @patch('store.views._fetch_cashfree_order_status')
    @patch('store.services.cashfree.requests.post')
    def test_cart_payment_order_and_invoice_apply_discount_consistently(self, payment_request, status_lookup):
        from decimal import Decimal

        self.product.price = Decimal('100.00')
        self.product.mrp = Decimal('100.00')
        self.product.discount = Decimal('20.00')
        self.product.hsn_code = '6403'
        self.product.save()
        GSTHSNRate.objects.create(
            hsn_code='6403',
            description='Footwear test classification',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        SellerGSTRegistration.objects.create(
            legal_name='Test Seller Private Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            is_default=True,
        )
        Cart.objects.create(user=self.user, product=self.product, quantity=2)
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='TEST-WATCH-VARIANT',
            price=Decimal('100.00'),
            mrp=Decimal('100.00'),
            stock=5,
        )
        Cart.objects.create(
            user=self.user,
            product=self.product,
            variant=variant,
            quantity=1,
        )
        self.client.force_login(self.user)

        cart_response = self.client.get(reverse('cart'))

        self.assertEqual(cart_response.status_code, 200)
        self.assertEqual(cart_response.context['total'], Decimal('240.00'))
        self.assertEqual(cart_response.context['total_mrp'], Decimal('300.00'))
        self.assertEqual(cart_response.context['total_discount'], Decimal('60.00'))
        self.assertContains(cart_response, '₹80.00')
        self.assertContains(cart_response, '₹300.00')
        self.assertContains(cart_response, '-₹60.00')
        self.assertContains(cart_response, '₹240.00')

        checkout_page = self.client.get(reverse('checkout'))
        self.assertEqual(checkout_page.status_code, 200)
        self.assertNotContains(checkout_page, 'GSTIN')
        self.assertNotContains(checkout_page, 'Billing State')
        self.assertContains(checkout_page, 'Total payable after discount')
        self.assertContains(checkout_page, 'Taxes are included in the displayed price.')
        self.assertContains(checkout_page, '₹240.00')
        checkout_html = checkout_page.content.decode()
        self.assertGreater(
            checkout_html.index('Proceed to Payment'),
            checkout_html.index('<form'),
        )
        self.assertGreater(
            checkout_html.rindex('</form>'),
            checkout_html.index('Proceed to Payment'),
        )

        payment_request.return_value.status_code = 200
        payment_request.return_value.json.return_value = {
            'payment_session_id': 'CF-SESSION-TEST',
            'order_status': 'ACTIVE',
        }
        checkout_response = self.client.post(reverse('checkout'), {
            'shipping_address': '12 Main Street',
            'shipping_city': 'Mumbai',
            'shipping_state': 'Maharashtra',
            'shipping_zipcode': '400001',
            'shipping_country': 'India',
        })

        order = Order.objects.get(user=self.user)
        self.assertRedirects(
            checkout_response,
            reverse('payment_checkout', args=[order.order_number]),
            fetch_redirect_response=False,
        )
        self.assertEqual(order.total_amount, Decimal('240.00'))
        self.assertEqual(order.cashfree_payment_session_id, 'CF-SESSION-TEST')
        self.assertEqual(order.customer_gstin, '')
        self.assertEqual(order.items.count(), 2)
        self.assertEqual(
            sum(order.items.values_list('price', flat=True)),
            Decimal('160.00'),
        )
        self.assertEqual(
            sum(order.items.values_list('mrp', flat=True)),
            Decimal('200.00'),
        )
        payment_payload = payment_request.call_args.kwargs['json']
        self.assertEqual(payment_payload['order_amount'], 240.0)
        self.assertEqual(payment_payload['order_id'], order.cashfree_order_id)
        # The Django test client uses http://testserver; Cashfree rejects
        # non-HTTPS callback URLs, so they must be omitted on plain HTTP.
        self.assertNotIn('order_meta', payment_payload)

        checkout_page = self.client.get(
            reverse('payment_checkout', args=[order.order_number])
        )
        self.assertEqual(checkout_page.status_code, 200)
        self.assertContains(checkout_page, 'paymentSessionId')
        self.assertContains(checkout_page, 'CF\\u002DSESSION\\u002DTEST')
        self.assertContains(checkout_page, 'sdk.cashfree.com')

        status_lookup.return_value = {
            'status': 'OK',
            'orderStatus': 'PAID',
            'referenceId': 'CF-TEST-REFERENCE',
        }
        self.client.get(reverse('payment_success'), {
            'order_id': order.cashfree_order_id,
        })
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'completed')
        invoice = GSTInvoice.objects.get(order=order)
        self.assertEqual(invoice.total_mrp, Decimal('300.00'))
        self.assertEqual(invoice.total_discount, Decimal('60.00'))
        self.assertEqual(invoice.taxable_amount, Decimal('203.39'))
        self.assertEqual(invoice.cgst_amount, Decimal('18.31'))
        self.assertEqual(invoice.sgst_amount, Decimal('18.30'))
        self.assertEqual(invoice.igst_amount, Decimal('0.00'))
        self.assertEqual(invoice.total_amount, Decimal('240.00'))
        self.assertEqual(invoice.amount_paid, Decimal('240.00'))
        self.assertEqual(invoice.balance_due, Decimal('0.00'))

        invoice_response = self.client.get(
            reverse('download_invoice', args=[order.order_number])
        )
        self.assertEqual(invoice_response.status_code, 200)
        self.assertContains(invoice_response, '-₹20.00')
        self.assertContains(invoice_response, '₹240.00')
        self.assertContains(invoice_response, 'GSTIN: 27ABCDE1234F1Z5')
        self.assertContains(invoice_response, 'HSN')

        from .services.email_service import _build_email_context

        email_context = _build_email_context(order)
        self.assertEqual(email_context['total_discount'], Decimal('60.00'))
        self.assertEqual(
            sum(entry['line_total'] for entry in email_context['items_data']),
            Decimal('240.00'),
        )
        from django.template.loader import render_to_string

        email_invoice = render_to_string('store/email/email_invoice.html', email_context)
        self.assertIn('-₹20.00', email_invoice)
        self.assertIn('₹160.00', email_invoice)

    def _create_unpaid_order(self, cashfree_order_id='ORD-TEST-CALLBACK'):
        return Order.objects.create(
            user=self.user,
            total_amount='100.00',
            shipping_address='1 Test Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            cashfree_order_id=cashfree_order_id,
        )

    @patch('store.views.time.sleep', return_value=None)
    @patch('store.views._fetch_cashfree_order_status')
    def test_pending_payment_keeps_order_pending(self, status_lookup, _sleep):
        self.client.force_login(self.user)
        order = self._create_unpaid_order('ORD-PENDING')
        status_lookup.return_value = {'orderStatus': 'PENDING'}

        response = self.client.get(
            reverse('payment_success'),
            {'order_id': order.cashfree_order_id},
        )

        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'pending')
        self.assertNotEqual(order.status, 'confirmed')
        self.assertRedirects(
            response,
            reverse('order_success', args=[order.order_number]),
        )

    @patch('store.views._fetch_cashfree_order_status')
    def test_failed_payment_marks_order_failed_without_confirming(self, status_lookup):
        self.client.force_login(self.user)
        order = self._create_unpaid_order('ORD-FAILED')
        status_lookup.return_value = {'orderStatus': 'FAILED'}

        response = self.client.get(
            reverse('payment_success'),
            {'order_id': order.cashfree_order_id},
        )

        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'failed')
        self.assertNotEqual(order.status, 'confirmed')
        self.assertRedirects(
            response,
            reverse('order_success', args=[order.order_number]),
        )

    @patch('store.views._fetch_cashfree_order_status')
    def test_webhook_confirms_paid_order_once(self, status_lookup):
        order = self._create_unpaid_order('ORD-WEBHOOK')
        status_lookup.return_value = {
            'orderStatus': 'PAID',
            'referenceId': 'REF-WEBHOOK',
        }

        response = self.client.post(
            reverse('payment_success'),
            {'orderId': order.cashfree_order_id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'completed')
        self.assertEqual(order.status, 'confirmed')
        self.assertEqual(order.cashfree_reference_id, 'REF-WEBHOOK')

        # A duplicate notification must not fail or re-create the invoice.
        second_response = self.client.post(
            reverse('payment_success'),
            {'orderId': order.cashfree_order_id},
        )
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(second_response.json()['status'], 'ok')

    @patch('store.views._fetch_cashfree_order_status')
    def test_v2_webhook_nested_payload_confirms_order(self, status_lookup):
        order = self._create_unpaid_order('ORD-V2-WEBHOOK')
        status_lookup.return_value = {
            'orderStatus': 'PAID',
            'referenceId': 'CF-ORDER-REFERENCE',
        }

        response = self.client.post(
            reverse('payment_success'),
            data=json.dumps({
                'type': 'PAYMENT_SUCCESS_WEBHOOK',
                'data': {'order': {'order_id': order.cashfree_order_id}},
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'completed')
        self.assertEqual(order.cashfree_reference_id, 'CF-ORDER-REFERENCE')

    @patch('store.views._fetch_cashfree_order_status')
    def test_dev_query_flag_cannot_mark_order_paid(self, status_lookup):
        self.client.force_login(self.user)
        order = self._create_unpaid_order('ORD-DEV-BACKDOOR')
        status_lookup.return_value = {'orderStatus': 'FAILED'}

        self.client.get(
            reverse('payment_success'),
            {'order_id': order.cashfree_order_id, 'dev': '1'},
        )

        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'failed')
        self.assertNotEqual(order.status, 'confirmed')

    @patch('store.services.cashfree.requests.post')
    def test_checkout_gateway_failure_keeps_cart_for_retry(self, payment_request):
        from decimal import Decimal

        self.product.price = Decimal('100.00')
        self.product.mrp = Decimal('100.00')
        self.product.hsn_code = '6403'
        self.product.save()
        GSTHSNRate.objects.create(
            hsn_code='6403',
            description='Checkout failure test',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        SellerGSTRegistration.objects.create(
            legal_name='Failure Test Seller Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            is_default=True,
        )
        Cart.objects.create(user=self.user, product=self.product, quantity=1)
        self.client.force_login(self.user)
        payment_request.return_value.status_code = 400
        payment_request.return_value.json.return_value = {
            'message': 'Gateway temporarily unavailable',
        }

        response = self.client.post(reverse('checkout'), {
            'shipping_address': '12 Main Street',
            'shipping_city': 'Mumbai',
            'shipping_state': 'Maharashtra',
            'shipping_zipcode': '400001',
            'shipping_country': 'India',
        })

        self.assertRedirects(response, reverse('checkout'))
        self.assertTrue(Cart.objects.filter(user=self.user).exists())
        order = Order.objects.get(user=self.user)
        self.assertEqual(order.payment_status, 'failed')

    @patch('store.services.cashfree.requests.post')
    def test_checkout_works_without_gst_configuration(self, payment_request):
        from decimal import Decimal

        self.product.price = Decimal('100.00')
        self.product.mrp = Decimal('100.00')
        self.product.hsn_code = '64041190'
        self.product.save()
        Cart.objects.create(user=self.user, product=self.product, quantity=1)
        self.client.force_login(self.user)

        checkout_page = self.client.get(reverse('checkout'))

        self.assertEqual(checkout_page.status_code, 200)
        self.assertNotContains(checkout_page, 'No active GST rate is configured')
        self.assertNotContains(checkout_page, 'Checkout is temporarily unavailable')
        self.assertContains(checkout_page, 'Total payable after discount')

        payment_request.return_value.status_code = 200
        payment_request.return_value.json.return_value = {
            'payment_session_id': 'CF-SESSION-NO-GST',
            'order_status': 'ACTIVE',
        }
        checkout_response = self.client.post(reverse('checkout'), {
            'shipping_address': '12 Main Street',
            'shipping_city': 'Mumbai',
            'shipping_state': 'Maharashtra',
            'shipping_zipcode': '400001',
            'shipping_country': 'India',
        })

        order = Order.objects.get(user=self.user)
        self.assertRedirects(
            checkout_response,
            reverse('payment_checkout', args=[order.order_number]),
            fetch_redirect_response=False,
        )
        self.assertEqual(order.total_amount, Decimal('100.00'))
        self.assertIsNone(order.seller_registration)
        self.assertTrue(order.cashfree_order_id)
        self.assertEqual(order.cashfree_payment_session_id, 'CF-SESSION-NO-GST')

    def test_hsn_rate_falls_back_to_parent_code(self):
        from decimal import Decimal
        from .services.gst import resolve_hsn_tax_rate

        GSTHSNRate.objects.create(
            hsn_code='6404',
            description='Footwear parent classification',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )

        hsn_code, gst_rate = resolve_hsn_tax_rate('64041190', 'Football shoes')

        self.assertEqual(hsn_code, '64041190')
        self.assertEqual(gst_rate, Decimal('18.00'))

    def test_invoice_is_generated_on_demand_after_gst_configuration(self):
        from decimal import Decimal

        self.product.hsn_code = '64041190'
        self.product.price = Decimal('100.00')
        self.product.mrp = Decimal('100.00')
        self.product.save()
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-ONDEMAND',
            total_amount='100.00',
            shipping_address='12 Main Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            payment_status='completed',
            status='confirmed',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=Decimal('100.00'),
            mrp=Decimal('100.00'),
        )
        SellerGSTRegistration.objects.create(
            legal_name='On Demand Seller Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            is_default=True,
        )
        GSTHSNRate.objects.create(
            hsn_code='6404',
            description='Footwear parent classification',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('download_invoice', args=[order.order_number]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(order.gst_invoices.exists())

    def test_invoice_download_falls_back_to_shiprocket_invoice(self):
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-SHIPROCKET-INVOICE',
            total_amount='3999.00',
            shipping_address='12 Main Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400067',
            payment_status='completed',
            status='delivered',
            invoice_url='https://shiprocket.example/invoice/1755193199',
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('download_invoice', args=[order.order_number]),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'], 'https://shiprocket.example/invoice/1755193199'
        )
        self.assertFalse(order.gst_invoices.exists())

    def test_customer_invoice_hides_customer_details_but_stores_them(self):
        from decimal import Decimal
        from .services.gst import generate_invoice_for_order

        order = Order.objects.create(
            user=self.user,
            order_number='ORD-PRIVATE-INVOICE',
            total_amount='100.00',
            customer_name='Secret Customer',
            shipping_address='12 Secret Lane',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            place_of_supply_state='Maharashtra',
            place_of_supply_state_code='27',
            payment_status='completed',
            status='confirmed',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=Decimal('100.00'),
            mrp=Decimal('100.00'),
            hsn_code='64041190',
            gst_rate=Decimal('18.00'),
            taxable_value=Decimal('84.75'),
            cgst_amount=Decimal('7.63'),
            sgst_amount=Decimal('7.62'),
        )
        SellerGSTRegistration.objects.create(
            legal_name='Seller Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            is_default=True,
        )
        invoice = generate_invoice_for_order(order)
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('download_invoice', args=[order.order_number]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Secret Customer')
        self.assertNotContains(response, '12 Secret Lane')
        self.assertContains(response, 'GSTIN: 27ABCDE1234F1Z5')

        invoice.refresh_from_db()
        self.assertEqual(invoice.customer_name, 'Secret Customer')
        self.assertIn('12 Secret Lane', invoice.billing_address)

    @patch('store.views._create_cashfree_payment_link')
    def test_payment_retry_creates_fresh_gateway_attempt(self, create_link):
        self.client.force_login(self.user)
        order = self._create_unpaid_order('ORD-RETRY-OLD')
        order.payment_status = 'failed'
        order.save(update_fields=['payment_status'])
        create_link.return_value = 'https://payments.example.test/retry'

        response = self.client.post(
            reverse('payment_retry', args=[order.order_number]),
        )

        self.assertRedirects(
            response,
            'https://payments.example.test/retry',
            fetch_redirect_response=False,
        )
        order.refresh_from_db()
        self.assertNotEqual(order.cashfree_order_id, 'ORD-RETRY-OLD')
        self.assertEqual(order.payment_status, 'pending')

    def test_payment_retry_requires_post(self):
        self.client.force_login(self.user)
        order = self._create_unpaid_order('ORD-RETRY-GET')

        response = self.client.get(
            reverse('payment_retry', args=[order.order_number]),
        )

        self.assertEqual(response.status_code, 405)

    def test_inclusive_tax_same_state_interstate_and_rounding(self):
        from decimal import Decimal
        from .services.gst import calculate_inclusive_tax

        intra = calculate_inclusive_tax(Decimal('1180.00'), Decimal('18'), False)
        self.assertEqual(intra['taxable_value'], Decimal('1000.00'))
        self.assertEqual(intra['cgst_amount'], Decimal('90.00'))
        self.assertEqual(intra['sgst_amount'], Decimal('90.00'))
        self.assertEqual(intra['igst_amount'], Decimal('0.00'))

        inter = calculate_inclusive_tax(Decimal('1180.00'), Decimal('18'), True)
        self.assertEqual(inter['taxable_value'], Decimal('1000.00'))
        self.assertEqual(inter['cgst_amount'], Decimal('0.00'))
        self.assertEqual(inter['sgst_amount'], Decimal('0.00'))
        self.assertEqual(inter['igst_amount'], Decimal('180.00'))

        rounded = calculate_inclusive_tax(Decimal('10.01'), Decimal('5'), False)
        self.assertEqual(rounded['taxable_value'], Decimal('9.53'))
        self.assertEqual(rounded['tax_amount'], Decimal('0.48'))
        self.assertEqual(
            rounded['cgst_amount'] + rounded['sgst_amount'],
            Decimal('0.48'),
        )

    def test_multiple_hsn_rates_and_credit_note_preserve_invoice(self):
        from decimal import Decimal
        from .services.gst import (
            create_credit_note,
            generate_invoice_for_order,
            snapshot_order_tax,
        )

        seller = SellerGSTRegistration.objects.create(
            legal_name='Multi Rate Seller Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            is_default=True,
        )
        GSTHSNRate.objects.create(
            hsn_code='6403',
            description='Leather footwear test',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        GSTHSNRate.objects.create(
            hsn_code='6404',
            description='Textile footwear test',
            gst_rate=Decimal('5.00'),
            effective_from='2025-01-01',
        )
        self.product.hsn_code = '6403'
        self.product.save(update_fields=['hsn_code'])
        second_product = Product.objects.create(
            name='Second test footwear',
            price=Decimal('105.00'),
            mrp=Decimal('105.00'),
            hsn_code='6404',
            is_active=True,
        )
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-GST-MULTI-RATE',
            total_amount=Decimal('223.00'),
            payment_status='completed',
            customer_name='GST Buyer',
            shipping_address='1 Customer Road',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            seller_registration=seller,
            place_of_supply_state_code='27',
        )
        first_variant = ProductVariant.objects.create(
            product=self.product,
            sku='GST-18-VARIANT',
            price=Decimal('118.00'),
            mrp=Decimal('118.00'),
        )
        second_variant = ProductVariant.objects.create(
            product=second_product,
            sku='GST-5-VARIANT',
            price=Decimal('105.00'),
            mrp=Decimal('105.00'),
        )
        first_item = OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=first_variant,
            quantity=1,
            price=Decimal('118.00'),
            mrp=Decimal('118.00'),
        )
        OrderItem.objects.create(
            order=order,
            product=second_product,
            variant=second_variant,
            quantity=1,
            price=Decimal('105.00'),
            mrp=Decimal('105.00'),
        )

        snapshot_order_tax(order, seller)
        invoice = generate_invoice_for_order(order)

        first_item.refresh_from_db()
        original_item_tax = first_item.gst_rate
        self.assertEqual(
            list(invoice.lines.order_by('gst_rate').values_list('gst_rate', flat=True)),
            [Decimal('5.00'), Decimal('18.00')],
        )
        self.assertEqual(invoice.total_gst, Decimal('23.00'))
        original_total = invoice.total_amount
        note = create_credit_note(
            invoice,
            {first_item.id: 1},
            'Customer return',
        )
        invoice.refresh_from_db()
        first_item.refresh_from_db()
        self.assertEqual(note.total_amount, Decimal('118.00'))
        self.assertEqual(note.total_gst, Decimal('18.00'))
        self.assertEqual(invoice.total_amount, original_total)
        self.assertEqual(first_item.gst_rate, original_item_tax)
        self.assertEqual(GSTCreditNote.objects.filter(invoice=invoice).count(), 1)

    def test_shipping_tax_uses_configured_hsn_and_buyer_gstin_place_of_supply(self):
        from decimal import Decimal
        from .services.gst import generate_invoice_for_order, snapshot_order_tax

        seller = SellerGSTRegistration.objects.create(
            legal_name='Interstate Seller Limited',
            gstin='27ABCDE1234F1Z5',
            address='1 Seller Street, Mumbai, Maharashtra',
            state='Maharashtra',
            state_code='27',
            shipping_hsn_code='996812',
            is_default=True,
        )
        GSTHSNRate.objects.create(
            hsn_code='6403',
            description='Footwear test classification',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        GSTHSNRate.objects.create(
            hsn_code='996812',
            description='Shipping test classification',
            gst_rate=Decimal('18.00'),
            effective_from='2025-01-01',
        )
        self.product.hsn_code = '6403'
        self.product.save(update_fields=['hsn_code'])
        variant = ProductVariant.objects.create(
            product=self.product,
            sku='GST-SHIPPING-TEST',
            price=Decimal('118.00'),
            mrp=Decimal('118.00'),
        )
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-GST-SHIPPING',
            total_amount=Decimal('236.00'),
            shipping_charge=Decimal('118.00'),
            payment_status='completed',
            customer_gstin='29ABCDE1234F1Z5',
            billing_state='Karnataka',
            shipping_address='1 Customer Road',
            shipping_city='Bengaluru',
            shipping_state='Karnataka',
            shipping_zipcode='560001',
            seller_registration=seller,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=variant,
            quantity=1,
            price=Decimal('118.00'),
            mrp=Decimal('118.00'),
        )

        snapshot_order_tax(order, seller)
        invoice = generate_invoice_for_order(order)

        self.assertEqual(invoice.place_of_supply_state, 'Karnataka')
        self.assertEqual(invoice.place_of_supply_state_code, '29')
        self.assertEqual(invoice.billing_state, 'Karnataka')
        self.assertEqual(invoice.shipping_hsn_code, '996812')
        self.assertEqual(invoice.shipping_taxable_value, Decimal('100.00'))
        self.assertEqual(invoice.shipping_igst_amount, Decimal('18.00'))
        self.assertEqual(invoice.shipping_cgst_amount, Decimal('0.00'))
        self.assertEqual(invoice.taxable_amount, Decimal('200.00'))
        self.assertEqual(invoice.igst_amount, Decimal('36.00'))
        self.assertEqual(invoice.total_gst, Decimal('36.00'))
        self.assertEqual(invoice.total_amount, Decimal('236.00'))
        order.refresh_from_db()
        from .services.email_service import _build_email_context
        email_context = _build_email_context(order)
        self.assertEqual(email_context['total_taxable'], Decimal('200.00'))
        self.assertEqual(email_context['total_igst'], Decimal('36.00'))
        from django.template.loader import render_to_string
        email_html = render_to_string(
            'store/email/email_invoice.html',
            email_context,
        )
        self.assertIn('Shipping GST (HSN 996812', email_html)

    def test_sample_workbook_columns_import_to_product_fields(self):
        from .import_utils import import_products_from_file
        from .sample_excel import SAMPLE_COLUMNS, generate_sample_excel

        workbook_buffer = generate_sample_excel()
        workbook_bytes = workbook_buffer.getvalue()
        import openpyxl
        generated_workbook = openpyxl.load_workbook(
            BytesIO(workbook_bytes),
            read_only=True,
            data_only=True,
        )
        data_sheet = generated_workbook['Sample Catalog']
        self.assertEqual(
            list(next(data_sheet.iter_rows(values_only=True))),
            [column[0] for column in SAMPLE_COLUMNS],
        )
        self.assertEqual(data_sheet.max_row, 2)
        generated_workbook.close()

        import_result = import_products_from_file(
            BytesIO(workbook_bytes),
            '.xlsx',
            download_images=False,
        )

        self.assertEqual(import_result['created'], 1, import_result['errors'])
        self.assertEqual(import_result['errors'], [])
        self.assertEqual(
            [column[0] for column in SAMPLE_COLUMNS].count('Country_Origin'),
            1,
        )

        product = Product.objects.get(sku='NWD001')
        self.assertEqual(product.parent_category_name, 'Footwear')
        self.assertEqual(product.child_category_name, 'Trail Running')
        self.assertEqual(product.sole_material, 'Rubber')
        self.assertEqual(product.marketer_address, 'Mumbai, Maharashtra')
        self.assertEqual(product.hsn_code, '64029990')
        self.assertEqual(product.external_variant_id, 'EXT-NWD001-UK7')
        self.assertEqual(product.collection_name, 'Trail Collection')
        self.assertEqual(product.warranty_time_period, '1 year')
        self.assertEqual(product.marketed_by, 'Example Sports India')
        self.assertEqual(product.manufacturer_detail, 'Example Footwear Ltd.')
        self.assertEqual(product.imported_by, 'Example Imports')
        self.assertEqual(product.upper_material, 'Mesh')
        self.assertEqual(product.size_type, 'UK')
        self.assertEqual(product.article, 'NWD001')
        self.assertEqual(product.size_chart, 'https://example.com/size-chart')
        self.assertEqual(product.product_details, 'Sample product details.')
        self.assertEqual(product.length, '30')
        self.assertEqual(product.height, '10')
        self.assertEqual(product.breadth, '20')
        self.assertEqual(product.dimensions_in_cms, '30 x 20 x 10')
        self.assertEqual(product.country_origin, 'India')

        self.assertEqual(product.weight, '0.5')
        self.assertEqual(product.variant_meta_weight, '0.5')
        self.assertEqual(product.variant_meta_length, '30')
        self.assertEqual(product.variant_meta_height, '10')
        self.assertEqual(product.variant_meta_breadth, '20')
        self.assertEqual(product.variant_meta_dimensions_in_cms, '30 x 20 x 10')
        self.assertEqual(product.variant_meta_country_origin, 'India')
        self.assertEqual(product.gst_sgst, 9)
        self.assertEqual(product.gst_cgst, 9)
        self.assertEqual(product.size, 'UK-7')
        self.assertEqual(product.color, 'Black')
        self.assertEqual(product.variants.get(sku='NWD001-BLK-UK7').barcode, '194497883373')
        self.assertEqual(
            product.image_url_1,
            'https://picsum.photos/seed/nwd001a/400/400',
        )
        self.assertEqual(
            product.image_url_2,
            'https://picsum.photos/seed/nwd001b/400/400',
        )
        self.assertEqual(
            product.image_url,
            'https://picsum.photos/seed/nwd001a/400/400|https://picsum.photos/seed/nwd001b/400/400',
        )
        self.assertEqual(product.variant_images.count(), 2)

    def test_import_without_store_column_lands_stock_in_default_store(self):
        from .import_utils import import_products_from_file
        from .sample_excel import generate_sample_excel

        store = Store.objects.create(
            manager_name='Default Import Store',
            email='default-import-store@example.com',
            phone='5555555555',
            address='Default import store address',
            store_id='DEFAULT-IMPORT-STORE',
        )

        import_result = import_products_from_file(
            BytesIO(generate_sample_excel().getvalue()),
            '.xlsx',
            download_images=False,
        )

        self.assertEqual(import_result['created'], 1, import_result['errors'])
        self.assertEqual(import_result['errors'], [])
        variant = Product.objects.get(sku='NWD001').variants.get(sku='NWD001-BLK-UK7')
        inventory = StoreInventory.objects.get(store=store, variant=variant)
        self.assertEqual(inventory.quantity, 15)
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 15)

    def test_import_reuses_existing_and_new_fallback_branches(self):
        from .import_utils import _batch_flush

        existing_branch = Branch.objects.create(name='Branch 999')
        another_product = Product.objects.create(
            name='Another Test Watch',
            price=199.99,
            stock=5,
            is_active=True,
        )
        third_product = Product.objects.create(
            name='Third Test Watch',
            price=149.99,
            stock=3,
            is_active=True,
        )
        branch_updates = [
            (self.product, '999', 2),
            (another_product, 'New Location', 4),
            (third_product, 'New Location', 5),
        ]

        _batch_flush(
            [], [], [], [], [], [], branch_updates,
            {'warnings': [], 'errors': []},
        )

        self.product.refresh_from_db()
        another_product.refresh_from_db()
        third_product.refresh_from_db()
        self.assertEqual(self.product.branch, existing_branch)
        self.assertEqual(
            another_product.branch_id,
            Branch.objects.get(name='Branch New Location').id,
        )
        self.assertEqual(third_product.branch_id, another_product.branch_id)
        self.assertEqual(Branch.objects.filter(name='Branch 999').count(), 1)
        self.assertEqual(Branch.objects.filter(name='Branch New Location').count(), 1)

    def test_order_admin_displays_first_product_image(self):
        from django.contrib import admin
        from .admin import OrderAdmin, OrderItemInline

        self.product.image_url = 'https://example.com/first.jpg|https://example.com/second.jpg'
        self.product.save(update_fields=['image_url'])
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-ADMIN-IMAGE',
            total_amount=299.99,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        item = OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=299.99,
            size='42',
        )
        order_item_inline = OrderItemInline(OrderItem, admin.site)

        self.assertIn(OrderItemInline, OrderAdmin.inlines)
        self.assertIn('https://example.com/first.jpg', str(order_item_inline.image_preview(item)))
        self.assertNotIn('https://example.com/second.jpg', str(order_item_inline.image_preview(item)))
        admin_order = OrderAdmin(Order, admin.site)
        preview = str(admin_order.items_preview(order))
        self.assertIn('https://example.com/first.jpg', preview)
        self.assertNotIn('https://example.com/second.jpg', preview)
        self.assertIn('Test Watch', preview)
        self.assertIn('Size: 42', preview)

    def test_order_list_displays_product_image_details_and_size(self):
        self.user.is_staff = True
        self.user.save(update_fields=['is_staff'])
        self.client.force_login(self.user)
        self.product.image_url = 'https://example.com/first.jpg|https://example.com/second.jpg'
        self.product.save(update_fields=['image_url'])
        order = Order.objects.create(
            user=self.user,
            order_number='ORD-ORDER-LIST-IMAGE',
            total_amount=299.99,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=299.99,
            size='42',
            sku='TEST-WATCH-42',
        )

        response = self.client.get(reverse('adm_order_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'https://example.com/first.jpg')
        self.assertNotContains(response, 'https://example.com/second.jpg')
        self.assertContains(response, 'Test Watch')
        self.assertContains(response, 'Size: 42')

    def test_product_detail_gallery_is_scoped_to_selected_color(self):
        from decimal import Decimal
        from .models import Color, ProductImage, Size

        black = Color.objects.create(name='Black', hex_code='#000000')
        red = Color.objects.create(name='Red', hex_code='#ff0000')
        size = Size.objects.create(name='UK 8')
        self.product.sku = 'STYLE-001'
        self.product.color = 'Black'
        self.product.save()
        black_variant = ProductVariant.objects.create(
            product=self.product,
            color=black,
            size=size,
            sku='STYLE-001-BLK-8',
            price=Decimal('80.00'),
            mrp=Decimal('100.00'),
            stock=4,
            barcode='BLACK-8',
        )
        ProductVariant.objects.create(
            product=self.product,
            color=red,
            size=size,
            sku='STYLE-001-RED-8',
            price=Decimal('90.00'),
            mrp=Decimal('100.00'),
            stock=3,
            barcode='RED-8',
        )
        ProductImage.objects.create(
            product=self.product,
            variant=black_variant,
            color=black,
            image_url='https://example.com/black-front.jpg',
            is_primary=True,
        )
        ProductImage.objects.create(
            product=self.product,
            variant=black_variant,
            color=black,
            image_url='https://example.com/black-side.jpg',
            sort_order=1,
        )
        ProductImage.objects.create(
            product=self.product,
            color=red,
            image_url='https://example.com/red-front.jpg',
            is_primary=True,
        )

        response = self.client.get(reverse('product_detail', args=[self.product.id]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context['product_images'],
            [
                'https://example.com/black-front.jpg',
                'https://example.com/black-side.jpg',
            ],
        )
        self.assertEqual(response.context['selected_color_name'], 'Black')
        self.assertEqual(len(response.context['color_options']), 2)
        self.assertEqual(response.context['detail_price'], Decimal('80.00'))
        self.assertEqual(response.context['initial_sku'], 'STYLE-001-BLK-8')

        red_response = self.client.get(
            reverse('product_detail', args=[self.product.id]),
            {'color_id': red.id},
        )
        self.assertEqual(red_response.context['selected_color_name'], 'Red')
        self.assertEqual(
            red_response.context['product_images'],
            ['https://example.com/red-front.jpg'],
        )

        variant_response = self.client.get(reverse('get_variant'), {
            'product_id': self.product.id,
            'color_id': black.id,
            'size_id': size.id,
        })
        self.assertEqual(variant_response.status_code, 200)
        self.assertEqual(
            variant_response.json()['images'],
            [
                'https://example.com/black-front.jpg',
                'https://example.com/black-side.jpg',
            ],
        )
        red_variant_response = self.client.get(reverse('get_variant'), {
            'product_id': self.product.id,
            'color_id': red.id,
            'size_id': size.id,
        })
        self.assertEqual(
            red_variant_response.json()['images'],
            ['https://example.com/red-front.jpg'],
        )

    def test_sku_color_gallery_does_not_merge_sibling_product_images(self):
        from decimal import Decimal
        from .models import Color, ProductImage

        black = Color.objects.create(name='Black', hex_code='#000000')
        red = Color.objects.create(name='Red', hex_code='#ff0000')
        self.product.sku = 'SHARED-STYLE'
        self.product.color = 'Black'
        self.product.save()
        ProductImage.objects.create(
            product=self.product,
            color=black,
            image_url='https://example.com/shared-black.jpg',
            is_primary=True,
        )
        red_product = Product.objects.create(
            name='Red sibling',
            sku='SHARED-STYLE',
            color='Red',
            price=Decimal('299.99'),
            mrp=Decimal('299.99'),
            stock=3,
            is_active=True,
        )
        ProductImage.objects.create(
            product=red_product,
            color=red,
            image_url='https://example.com/shared-red.jpg',
            is_primary=True,
        )

        response = self.client.get(reverse('product_detail', args=[self.product.id]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context['product_images'],
            ['https://example.com/shared-black.jpg'],
        )
        self.assertEqual(
            {option['name'] for option in response.context['color_options']},
            {'Black', 'Red'},
        )

        variant_response = self.client.get(
            reverse('product_variants_by_sku', args=['SHARED-STYLE', 'Black'])
        )
        self.assertEqual(variant_response.status_code, 200)
        self.assertEqual(
            variant_response.json()['images'],
            ['https://example.com/shared-black.jpg'],
        )


class AdminShipmentWorkflowTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            username='admin',
            password='testpass123',
            is_staff=True,
        )
        self.client.force_login(self.admin)

        product = Product.objects.create(name='Shipment Test Product')
        variant = ProductVariant.objects.create(product=product, sku='SHIP-TEST-001')
        self.original_store = Store.objects.create(
            manager_name='Original Store',
            email='original-store@example.com',
            phone='1111111111',
            address='Original address',
            store_id='ORIGINAL',
            is_active=True,
        )
        self.reallocation_store = Store.objects.create(
            manager_name='Reallocation Store',
            email='reallocation-store@example.com',
            phone='2222222222',
            address='Reallocation address',
            store_id='REALLOCATED',
            is_active=True,
        )
        StoreInventory.objects.create(
            store=self.original_store,
            variant=variant,
            quantity=3,
        )
        StoreInventory.objects.create(
            store=self.reallocation_store,
            variant=variant,
            quantity=10,
        )
        self.order = Order.objects.create(
            user=self.admin,
            order_number='ORD-SHIP-TEST',
            total_amount=100,
            status='allocated',
            assigned_store=self.original_store,
            shipping_address='Customer address',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
        )
        OrderItem.objects.create(
            order=self.order,
            product=product,
            variant=variant,
            quantity=2,
            price=50,
        )

    @patch('store.admin_dashboard_views.process_shipment')
    def test_pack_posts_to_shiprocket_pipeline_and_marks_order_packed(self, process_shipment):
        response = self.client.post(reverse('adm_create_shipment', args=[self.order.id]))

        self.assertRedirects(response, reverse('adm_order_detail', args=[self.order.id]))
        process_shipment.assert_called_once()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'packed')

    @patch('store.services.shiprocket.cancel_shiprocket_order')
    def test_cancel_restores_stock_and_reallocates_to_available_store(self, cancel_shiprocket_order):
        self.order.status = 'packed'
        self.order.shiprocket_order_id = '123456'
        self.order.shipment_id = '654321'
        self.order.shipping_status = 'shipment_created'
        self.order.save()

        response = self.client.post(
            reverse('adm_cancel_reallocate_shipment', args=[self.order.id])
        )

        self.assertRedirects(response, reverse('adm_order_detail', args=[self.order.id]))
        cancel_shiprocket_order.assert_called_once_with('123456')
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'allocated')
        self.assertEqual(self.order.assigned_store, self.reallocation_store)
        self.assertEqual(self.order.shipping_status, 'cancelled')
        self.assertEqual(self.order.shiprocket_order_id, '')
        self.assertEqual(
            StoreInventory.objects.get(store=self.original_store).quantity,
            5,
        )
        self.assertEqual(
            StoreInventory.objects.get(store=self.reallocation_store).quantity,
            8,
        )

    @patch('store.services.shiprocket.cancel_shiprocket_order')
    def test_failed_shiprocket_cancel_does_not_change_order_or_stock(self, cancel_shiprocket_order):
        from .services.shiprocket import ShiprocketError

        self.order.status = 'packed'
        self.order.shiprocket_order_id = '123456'
        self.order.shipment_id = '654321'
        self.order.shipping_status = 'shipment_created'
        self.order.save()
        cancel_shiprocket_order.side_effect = ShiprocketError('remote cancellation rejected')

        self.client.post(reverse('adm_cancel_reallocate_shipment', args=[self.order.id]))

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'packed')
        self.assertEqual(self.order.assigned_store, self.original_store)
        self.assertEqual(self.order.shiprocket_order_id, '123456')
        self.assertEqual(
            StoreInventory.objects.get(store=self.original_store).quantity,
            3,
        )

    @patch('store.admin_dashboard_views.process_shipment')
    def test_admin_can_retry_courier_assignment_without_recreating_order(self, process_shipment):
        self.order.shiprocket_order_id = 'SR-ORDER-RETRY'
        self.order.shipment_id = 'SR-SHIPMENT-RETRY'
        self.order.save(update_fields=['shiprocket_order_id', 'shipment_id'])

        response = self.client.post(
            reverse('adm_retry_shiprocket_shipment', args=[self.order.id])
        )

        self.assertRedirects(response, reverse('adm_order_detail', args=[self.order.id]))
        process_shipment.assert_called_once()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'packed')

    def test_order_detail_renders_manifest_link_from_shiprocket_response(self):
        self.order.shiprocket_response = '{"manifest_url": "https://example.com/manifest.pdf"}'
        self.order.shipment_id = '654321'
        self.order.save(update_fields=['shiprocket_response', 'shipment_id'])

        response = self.client.get(reverse('adm_order_detail', args=[self.order.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'https://example.com/manifest.pdf')

    def test_order_detail_offers_shipment_document_actions(self):
        self.order.shiprocket_order_id = 'SR-ORDER-DOCS'
        self.order.shipment_id = 'SR-SHIPMENT-DOCS'
        self.order.awb_code = 'AWB-DOCS'
        self.order.save(update_fields=[
            'shiprocket_order_id', 'shipment_id', 'awb_code',
        ])

        response = self.client.get(reverse('adm_order_detail', args=[self.order.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Schedule Pickup')
        self.assertContains(response, 'Generate Manifest')
        self.assertContains(response, 'Generate Label')
        self.assertContains(response, 'Generate Invoice')


class ShiprocketRequestTests(SimpleTestCase):
    @patch('store.services.shiprocket._do_request')
    def test_serviceability_uses_documented_get_endpoint_and_query_parameters(self, do_request):
        from .services.shiprocket import get_courier_serviceability

        order = SimpleNamespace(
            shipping_zipcode='416502',
            assigned_store=SimpleNamespace(pincode='400067'),
        )

        get_courier_serviceability(
            order,
            package={
                'weight_kg': 0.5,
                'length_cm': 10,
                'breadth_cm': 10,
                'height_cm': 10,
            },
            pickup_location='Test Pickup',
        )

        do_request.assert_called_once_with(
            'GET',
            'courier/serviceability/',
            timeout=20,
            params={
                'pickup_postcode': '400067',
                'delivery_postcode': '416502',
                'weight': 0.5,
                'length': 10,
                'breadth': 10,
                'height': 10,
                'cod': 0,
            },
        )

    @patch('store.services.shiprocket._registered_pickup_for_quote', return_value={
        'pickup_location': 'Home',
        'pin_code': '400067',
    })
    @patch('store.services.shiprocket.resolve_store_pickup_location')
    @patch('store.services.shiprocket._do_request')
    def test_serviceability_uses_registered_pickup_when_store_pickup_missing(
        self, do_request, resolve_pickup, registered_pickup,
    ):
        from .services.shiprocket import ShiprocketError, get_courier_serviceability

        resolve_pickup.side_effect = ShiprocketError('pickup not registered')
        store = SimpleNamespace(pincode='400095', store_id='AS01')
        order = SimpleNamespace(shipping_zipcode='416502', assigned_store=store)

        get_courier_serviceability(
            order,
            package={
                'weight_kg': 0.5,
                'length_cm': 10,
                'breadth_cm': 10,
                'height_cm': 10,
            },
        )

        registered_pickup.assert_called_once_with()
        self.assertEqual(
            do_request.call_args.kwargs['params']['pickup_postcode'],
            '400067',
        )

    @patch('store.services.shiprocket._do_request')
    def test_invoice_posts_shiprocket_order_id_as_integer_array(self, do_request):
        from .services.shiprocket import print_invoice

        print_invoice('987654321')

        do_request.assert_called_once_with(
            'POST',
            'orders/print/invoice',
            {'ids': [987654321]},
        )

    @patch('store.services.shiprocket._do_request')
    def test_label_posts_shipment_id_as_integer_array(self, do_request):
        from .services.shiprocket import generate_label

        generate_label('16104408')

        do_request.assert_called_once_with(
            'POST',
            'courier/generate/label',
            {'shipment_id': [16104408]},
        )

    @patch('store.services.shiprocket._do_request')
    def test_manifest_posts_shipment_id_as_integer_array(self, do_request):
        from .services.shiprocket import generate_manifest

        generate_manifest('16090109')

        do_request.assert_called_once_with(
            'POST',
            'manifests/generate',
            {'shipment_id': [16090109]},
        )

    @patch('store.services.shiprocket._do_request')
    def test_print_manifest_posts_shiprocket_order_ids_as_integer_array(self, do_request):
        from .services.shiprocket import print_manifest

        print_manifest('16255275,16255276')

        do_request.assert_called_once_with(
            'POST',
            'manifests/print',
            {'order_ids': [16255275, 16255276]},
        )

    @patch('store.services.shiprocket._do_request')
    def test_generate_manifest_tolerates_already_generated_error(self, do_request):
        from .services.shiprocket import ShiprocketError, generate_manifest

        error = ShiprocketError(
            'manifests/generate failed (400). Manifest already generated for some shipment_ids'
        )
        error.status_code = 400
        do_request.side_effect = error

        self.assertEqual(generate_manifest('16090109'), {})

    @patch('store.services.shiprocket._do_request')
    def test_awb_assignment_uses_the_rate_checked_courier(self, do_request):
        from .services.shiprocket import assign_awb

        assign_awb('SR-SHIPMENT-1', courier_id='123')

        do_request.assert_called_once_with(
            'POST',
            'courier/assign/awb',
            {'shipment_id': 'SR-SHIPMENT-1', 'courier_id': '123'},
        )

    @patch('store.services.shiprocket._do_request')
    def test_awb_tracking_uses_documented_url_path(self, do_request):
        from .services.shiprocket import track_awb

        track_awb('AWB 123')

        do_request.assert_called_once_with(
            'GET', 'courier/track/awb/AWB%20123', timeout=15
        )

    def test_auth_header_uses_bearer_token(self):
        from .services.shiprocket import _get_headers

        self.assertEqual(
            _get_headers('jwt-token')['Authorization'],
            'Bearer jwt-token',
        )


class TrackOrderPageTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='track-order-customer',
            email='track-order@example.com',
        )
        self.order = Order.objects.create(
            user=self.user,
            order_number='ORD-TRACK-PAGE',
            total_amount=999,
            payment_status='completed',
            shipping_status='in_transit',
            customer_name='Track Customer',
            customer_mobile='9876543210',
            shipping_address='12 Main Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            shipping_country='India',
            shipment_id='SR-SHIP-1',
        )

    @patch('store.views.sync_tracking_status')
    def test_track_order_renders_premium_timeline(self, sync_tracking):
        sync_tracking.return_value = None

        response = self.client.get(
            reverse('track_order', args=[self.order.order_number])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'store/track_order.html')
        self.assertContains(response, 'track-order.css')
        self.assertContains(response, 'track-order.js')
        self.assertContains(response, 'to-loading-layer')
        self.assertContains(response, 'data-status-key="in_transit"')
        self.assertContains(response, 'data-step-key="in_transit"')
        self.assertContains(response, 'to-journey-vehicle')
        self.assertContains(response, 'to-timeline')
        self.assertContains(response, 'Shipment Information')
        self.assertContains(response, 'Your package is moving through our delivery network.')
        for label in (
            'Order Placed',
            'Payment Confirmed',
            'Shipment Created',
            'Picked Up',
            'In Transit',
            'Out for Delivery',
            'Delivered',
        ):
            with self.subTest(label=label):
                self.assertContains(response, label)

        html = response.content.decode('utf-8')
        self.assertEqual(html.count('is-done'), 5)
        self.assertEqual(html.count('is-current'), 1)

        steps = {step['key']: step for step in response.context['tracking_steps']}
        self.assertTrue(steps['in_transit']['current'])
        self.assertFalse(steps['out_for_delivery']['done'])
        self.assertFalse(steps['delivered']['done'])
        sync_tracking.assert_called_once()

    @patch('store.views.sync_tracking_status')
    def test_copy_control_only_renders_with_tracking_value(self, sync_tracking):
        sync_tracking.return_value = None
        self.order.tracking_number = 'AWB-TRACK-123'
        self.order.save(update_fields=['tracking_number'])

        response = self.client.get(
            reverse('track_order', args=[self.order.order_number])
        )

        self.assertContains(response, 'AWB-TRACK-123')
        self.assertContains(response, 'to-copy-btn')
        self.assertContains(response, 'Copied!')

        self.order.tracking_number = ''
        self.order.awb_code = ''
        self.order.save(update_fields=['tracking_number', 'awb_code'])

        response = self.client.get(
            reverse('track_order', args=[self.order.order_number])
        )
        self.assertNotContains(response, 'to-copy-btn')

    @patch('store.views.sync_tracking_status')
    def test_track_order_delivered_state_marks_every_step_complete(self, sync_tracking):
        sync_tracking.return_value = None
        self.order.shipping_status = 'delivered'
        self.order.status = 'delivered'
        self.order.save(update_fields=['shipping_status', 'status'])

        response = self.client.get(
            reverse('track_order', args=[self.order.order_number])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'is-delivered')
        self.assertContains(response, 'Your order has been delivered successfully.')
        self.assertEqual(response.content.decode('utf-8').count('is-done'), 7)

    @patch('store.views.sync_tracking_status')
    def test_estimated_delivery_only_renders_with_actual_data(self, sync_tracking):
        sync_tracking.return_value = None
        url = reverse('track_order', args=[self.order.order_number])

        response = self.client.get(url)
        self.assertNotContains(response, '<dt>Estimated Delivery Date</dt>')

        sync_tracking.return_value = {'data': {'etd': '25 Nov 2026'}}
        response = self.client.get(url)
        self.assertContains(response, '<dt>Estimated Delivery Date</dt>')
        self.assertContains(response, '25 Nov 2026')

    @patch('store.views.sync_tracking_status')
    def test_exception_states_render_clear_messages(self, sync_tracking):
        sync_tracking.return_value = None
        url = reverse('track_order', args=[self.order.order_number])

        for shipping_status, message in (
            ('rto', 'The shipment is on its way back to the origin warehouse.'),
            ('cancelled', 'This shipment has been cancelled.'),
        ):
            with self.subTest(shipping_status=shipping_status):
                self.order.shipping_status = shipping_status
                self.order.save(update_fields=['shipping_status'])

                response = self.client.get(url)
                self.assertContains(response, 'is-exception')
                self.assertContains(response, message)


class ShiprocketTrackingSyncTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='tracking-sync-customer',
            email='tracking-sync@example.com',
        )
        self.order = Order.objects.create(
            user=self.user,
            order_number='ORD-TRACK-SYNC',
            total_amount=999,
            payment_status='completed',
            shipping_status='shipment_created',
            customer_name='Sync Customer',
            customer_mobile='9876543210',
            shipping_address='12 Main Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            awb_code='AWB-SYNC-1',
            shipment_id='SHIP-SYNC-1',
            shiprocket_response=json.dumps({
                'manifest_url': 'https://example.com/manifest.pdf',
            }),
        )

    @patch('store.services.shiprocket.track_awb')
    def test_sync_parses_live_awb_tracking_response(self, mock_track_awb):
        from .services.shiprocket import sync_tracking_status

        mock_track_awb.return_value = {
            'tracking_data': {
                'track_status': 1,
                'shipment_status': 42,
                'shipment_track': [{
                    'awb_code': 'AWB-SYNC-1',
                    'current_status': 'PICKED UP',
                    'current_status_id': 42,
                }],
                'shipment_track_activities': [{
                    'date': '2026-11-26 16:00:05',
                    'activity': 'Picked up',
                    'location': 'MALAD SERVICE CENTER, MUMBAI',
                    'sr-status': 42,
                    'sr-status-label': 'PICKED UP',
                }],
                'track_url': 'https://shiprocket.co/tracking/AWB-SYNC-1',
                'etd': '27 Nov 2026',
            }
        }

        result = sync_tracking_status(self.order)
        self.order.refresh_from_db()

        self.assertEqual(self.order.shipping_status, 'picked_up')
        self.assertEqual(
            self.order.tracking_url, 'https://shiprocket.co/tracking/AWB-SYNC-1'
        )
        self.assertEqual(result['data']['etd'], '27 Nov 2026')

        saved = json.loads(self.order.shiprocket_response)
        self.assertEqual(saved['manifest_url'], 'https://example.com/manifest.pdf')
        self.assertEqual(saved['tracking']['etd'], '27 Nov 2026')

        history = TrackingHistory.objects.get(order=self.order)
        self.assertEqual(history.status, 'picked_up')
        self.assertEqual(history.location, 'MALAD SERVICE CENTER, MUMBAI')

    @patch('store.services.shiprocket.track_awb')
    def test_sync_still_accepts_legacy_data_response(self, mock_track_awb):
        from .services.shiprocket import sync_tracking_status

        mock_track_awb.return_value = {
            'data': {
                'shipment_status': 'IN_TRANSIT',
                'awb_code': 'AWB-SYNC-1',
                'track_url': 'https://shiprocket.co/tracking/AWB-SYNC-1',
            }
        }

        sync_tracking_status(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'in_transit')

    @patch('store.services.shiprocket.track_awb')
    def test_stale_tracking_does_not_move_shipment_backwards(self, mock_track_awb):
        from .services.shiprocket import sync_tracking_status

        self.order.shipping_status = 'out_for_delivery'
        self.order.save(update_fields=['shipping_status'])
        mock_track_awb.return_value = {
            'tracking_data': {
                'track_status': 1,
                'shipment_status': 1,
                'shipment_track': [{
                    'current_status': 'NEW',
                    'current_status_id': 1,
                }],
            }
        }

        sync_tracking_status(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'out_for_delivery')
        self.assertFalse(TrackingHistory.objects.filter(order=self.order).exists())

    @patch('store.services.shiprocket.track_awb')
    @patch('store.services.shiprocket.track_shipment')
    def test_sync_reports_when_no_tracking_data_is_published(
        self, mock_track_shipment, mock_track_awb
    ):
        from .services.shiprocket import ShiprocketError, sync_tracking_status

        mock_track_awb.return_value = {
            'tracking_data': {'track_status': 0, 'shipment_status': ''}
        }
        mock_track_shipment.side_effect = ShiprocketError('not available')

        with self.assertRaises(ShiprocketError):
            sync_tracking_status(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.shipping_status, 'shipment_created')


class ShiprocketOrderPayloadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='shiprocket-customer',
            email='customer@example.com',
            first_name='Onkar',
            last_name='Sutar',
        )
        self.product = Product.objects.create(
            name='Payload Watch',
            sku='WATCH-001',
            hsn_code='910221',
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='WATCH-001-BLACK',
        )
        self.store = Store.objects.create(
            manager_name='Payload Store Manager',
            email='payload-store@example.com',
            phone='9876543210',
            contact_number='9123456789',
            address='1 Store Road',
            store_id='PICKUP-STORE',
            city='Pune',
            state='Maharashtra',
            pincode='411001',
        )
        self.order = Order.objects.create(
            user=self.user,
            order_number='ORD-SHIPROCKET-PAYLOAD',
            total_amount=2999,
            assigned_store=self.store,
            customer_name='Onkar Sutar',
            customer_mobile='9876543210',
            shipping_address='12 Main Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_zipcode='400001',
            shipping_country='India',
        )
        OrderItem.objects.create(
            order=self.order,
            product=self.product,
            variant=self.variant,
            quantity=2,
            price=1499.50,
            mrp=1999.50,
            sku='WATCH-001-BLACK',
        )

    def test_build_shipment_package_defaults_invalid_weight_to_500_grams(self):
        from decimal import Decimal
        from .services.shiprocket import build_shipment_package

        self.product.variant_meta_length = '10'
        self.product.variant_meta_breadth = '10'
        self.product.variant_meta_height = '10'
        self.product.save(update_fields=[
            'variant_meta_length',
            'variant_meta_breadth',
            'variant_meta_height',
        ])

        for invalid_weight in ('', 'abc', '0', '-5', 'NaN'):
            with self.subTest(weight=invalid_weight):
                self.product.variant_meta_weight = invalid_weight
                self.product.save(update_fields=['variant_meta_weight'])

                package = build_shipment_package(self.order)

                # 500 g fallback per unit, and this order has 2 units.
                self.assertEqual(package['weight_kg'], Decimal('1'))

    def test_build_shipment_package_converts_kg_weight_metadata_to_grams(self):
        from decimal import Decimal
        from .services.shiprocket import build_shipment_package

        # Catalog sheets store 0.5 kg; shipment code must send 0.5 kg per unit,
        # not 0.0005 kg, or Shiprocket's dead weight is effectively zero.
        self.product.variant_meta_weight = '0.5'
        self.product.save(update_fields=['variant_meta_weight'])

        package = build_shipment_package(self.order)

        self.assertEqual(package['weight_kg'], Decimal('1'))

    def test_default_watch_box_keeps_applied_weight_at_dead_weight(self):
        from .services.shiprocket import build_shipment_package

        package = build_shipment_package(self.order)

        # 2 x 20 x 15 x 8 cm = 4800 cm3 -> 0.96 kg volumetric, below 1 kg dead.
        self.assertLessEqual(package['volumetric_weight_kg'], package['weight_kg'])
        self.assertEqual(package['chargeable_weight_kg'], package['weight_kg'])

    def test_product_parcel_metadata_defaults(self):
        product = Product.objects.create(name='Parcel Defaults Watch')

        self.assertEqual(product.variant_meta_weight, '500')
        self.assertEqual(product.variant_meta_length, '20')
        self.assertEqual(product.variant_meta_height, '8')
        self.assertEqual(product.variant_meta_breadth, '15')

    def test_build_shipment_package_defaults_invalid_dimensions(self):
        from decimal import Decimal
        from .services.shiprocket import build_shipment_package

        metadata_fields = [
            'variant_meta_weight',
            'variant_meta_length',
            'variant_meta_height',
            'variant_meta_breadth',
        ]
        for field_name in metadata_fields:
            setattr(self.product, field_name, '')
        self.product.save(update_fields=metadata_fields)

        package = build_shipment_package(self.order)

        # 2 units in this order: length is summed, breadth/height are maxima.
        self.assertEqual(package['weight_kg'], Decimal('1'))
        self.assertEqual(package['length_cm'], Decimal('40'))
        self.assertEqual(package['breadth_cm'], Decimal('15'))
        self.assertEqual(package['height_cm'], Decimal('8'))

    @patch('store.services.shiprocket.resolve_store_pickup_location', return_value='Payload Store')
    @patch('store.services.shiprocket._do_request')
    def test_serviceability_sends_default_parcel_metadata(self, do_request, resolve_pickup):
        from .services.shiprocket import get_courier_serviceability

        metadata_fields = [
            'variant_meta_weight',
            'variant_meta_length',
            'variant_meta_height',
            'variant_meta_breadth',
        ]
        for field_name in metadata_fields:
            setattr(self.product, field_name, '')
        self.product.save(update_fields=metadata_fields)

        get_courier_serviceability(self.order)

        method, endpoint = do_request.call_args.args
        params = do_request.call_args.kwargs['params']
        self.assertEqual((method, endpoint), ('GET', 'courier/serviceability/'))
        self.assertEqual(params['weight'], 1.0)
        self.assertEqual(params['length'], 40.0)
        self.assertEqual(params['breadth'], 15.0)
        self.assertEqual(params['height'], 8.0)

    @override_settings(
        SHIPROCKET_PACKAGE_LENGTH=30,
        SHIPROCKET_PACKAGE_BREADTH=20,
        SHIPROCKET_PACKAGE_HEIGHT=10,
        SHIPROCKET_PACKAGE_WEIGHT=0.1,
    )
    @patch('store.services.shiprocket._do_request')
    def test_create_order_sends_saved_customer_order_and_package_data(self, do_request):
        from .services.shiprocket import create_order

        create_order(
            self.order,
            package={
                'length_cm': 30,
                'breadth_cm': 20,
                'height_cm': 10,
                'weight_kg': 0.1,
            },
            pickup_location='Main Warehouse',
        )

        method, endpoint, payload = do_request.call_args.args
        self.assertEqual((method, endpoint), ('POST', 'orders/create/adhoc'))
        self.assertEqual(payload['order_id'], self.order.order_number)
        self.assertEqual(payload['pickup_location'], 'Main Warehouse')
        self.assertEqual(payload['billing_customer_name'], 'Onkar')
        self.assertEqual(payload['billing_last_name'], 'Sutar')
        self.assertEqual(payload['billing_phone'], '9876543210')
        self.assertEqual(payload['shipping_phone'], '9876543210')
        self.assertEqual(payload['shipping_pincode'], '400001')
        self.assertEqual(payload['order_items'], [{
            'name': 'Payload Watch',
            'sku': 'WATCH-001-BLACK',
            'units': 2,
            'selling_price': 1499.5,
            'discount': 0,
            'hsn': '910221',
        }])
        self.assertEqual(payload['sub_total'], 2999)
        self.assertEqual(
            (payload['length'], payload['breadth'], payload['height'], payload['weight']),
            (30, 20, 10, 0.1),
        )

    @patch('store.services.shiprocket._do_request')
    def test_sync_store_pickup_location_creates_and_persists_store_origin(self, do_request):
        from .services.shiprocket import sync_store_pickup_location

        registered_location = {
            'pickup_location': 'PICKUP-STORE',
            'name': 'Payload Store Manager',
            'email': 'payload-store@example.com',
            'phone': '9123456789',
            'address': '1 Store Road',
            'city': 'Pune',
            'state': 'Maharashtra',
            'pin_code': '411001',
        }
        do_request.side_effect = [
            {'data': {'shipping_address': []}},
            {'success': True},
            {'data': {'shipping_address': [registered_location]}},
        ]

        pickup_name = sync_store_pickup_location(self.store)

        self.assertEqual(pickup_name, 'PICKUP-STORE')
        self.store.refresh_from_db()
        self.assertEqual(self.store.shiprocket_pickup_location, 'PICKUP-STORE')
        self.assertEqual(do_request.call_args_list[1].args[:2], (
            'POST',
            'settings/company/addpickup',
        ))
        self.assertEqual(do_request.call_args_list[1].args[2], {
            'pickup_location': 'PICKUP-STORE',
            'name': 'Payload Store Manager',
            'email': 'payload-store@example.com',
            'phone': '9123456789',
            'address': '1 Store Road',
            'address_2': '',
            'city': 'Pune',
            'state': 'Maharashtra',
            'country': 'India',
            'pin_code': '411001',
        })

    @patch('store.services.shiprocket._do_request')
    def test_sync_store_pickup_location_updates_changed_registered_details(self, do_request):
        from .services.shiprocket import sync_store_pickup_location

        self.store.shiprocket_pickup_location = 'Main Pickup'
        self.store.save(update_fields=['shiprocket_pickup_location'])
        current_location = {
            'pickup_location': 'Main Pickup',
            'name': 'Payload Store Manager',
            'email': 'payload-store@example.com',
            'phone': '9999999999',
            'address': '1 Store Road',
            'city': 'Pune',
            'state': 'Maharashtra',
            'pin_code': '411001',
        }
        updated_location = dict(current_location, phone='9123456789')
        do_request.side_effect = [
            {'data': {'shipping_address': [current_location]}},
            {'success': True},
            {'data': {'shipping_address': [updated_location]}},
        ]

        self.assertEqual(sync_store_pickup_location(self.store), 'Main Pickup')

        self.assertEqual(do_request.call_args_list[1].args[:2], (
            'POST',
            'settings/company/updatepickup',
        ))

    @patch('store.services.shiprocket.create_order')
    @patch('store.services.shiprocket.assign_awb')
    @patch('store.services.shiprocket.generate_pickup')
    @patch('store.services.shiprocket.generate_manifest')
    @patch('store.services.shiprocket.print_manifest')
    @patch('store.services.shiprocket.generate_label')
    @patch('store.services.shiprocket.print_invoice')
    @patch('store.services.shiprocket.get_courier_serviceability')
    @patch('store.services.shiprocket.sync_store_pickup_location', return_value='Payload Store')
    def test_process_shipment_persists_ids_courier_and_document_urls(
        self,
        sync_pickup,
        get_serviceability,
        print_invoice,
        generate_label,
        print_manifest,
        generate_manifest,
        generate_pickup,
        assign_awb,
        create_order,
    ):
        from .services.shiprocket import process_shipment

        self.product.variant_meta_weight = '100'
        self.product.variant_meta_length = '10'
        self.product.variant_meta_breadth = '10'
        self.product.variant_meta_height = '10'
        self.product.save(update_fields=[
            'variant_meta_weight',
            'variant_meta_length',
            'variant_meta_breadth',
            'variant_meta_height',
        ])
        self.store.pincode = '411001'
        self.store.save(update_fields=['pincode'])
        get_serviceability.return_value = {
            'data': {
                'available_courier_companies': [{
                    'courier_company_id': 10,
                    'courier_name': 'Courier One',
                    'rate': 100,
                }],
            },
        }
        create_order.return_value = {'order_id': 'SR-ORDER-1', 'shipment_id': 'SR-SHIP-1'}
        assign_awb.return_value = {
            'response': {'data': {'awb_code': 'AWB-1', 'courier_name': 'Courier One'}}
        }
        generate_pickup.return_value = {'response': {'status': 'scheduled'}}
        generate_manifest.return_value = {}
        print_manifest.return_value = {'manifest_url': 'https://example.com/manifest.pdf'}
        generate_label.return_value = {'label_url': 'https://example.com/label.pdf'}
        print_invoice.return_value = {'invoice_url': 'https://example.com/invoice.pdf'}

        self.assertTrue(process_shipment(self.order))

        self.order.refresh_from_db()
        self.assertEqual(self.order.shiprocket_order_id, 'SR-ORDER-1')
        self.assertEqual(self.order.shipment_id, 'SR-SHIP-1')
        self.assertEqual(self.order.awb_code, 'AWB-1')
        self.assertEqual(self.order.courier_name, 'Courier One')
        self.assertEqual(self.order.tracking_number, 'AWB-1')
        self.assertEqual(self.order.label_url, 'https://example.com/label.pdf')
        self.assertEqual(self.order.invoice_url, 'https://example.com/invoice.pdf')
        self.assertIn('https://example.com/manifest.pdf', self.order.shiprocket_response)


class ChatbotLangChainTests(SimpleTestCase):
    @override_settings(
        GROQ_API_KEY='test-api-key',
        GROQ_MODEL='Openai/gpt-oss-120b',
    )
    @patch('langchain_groq.ChatGroq')
    def test_llm_uses_django_configuration_and_canonical_model_id(self, chat_groq):
        from .views import _chatbot_llm

        _chatbot_llm()

        chat_groq.assert_called_once_with(
            model='openai/gpt-oss-120b',
            api_key='test-api-key',
            temperature=0.3,
        )

    @override_settings(GROQ_API_KEY='')
    @patch('langchain_groq.ChatGroq')
    def test_llm_is_disabled_without_an_api_key(self, chat_groq):
        from .views import _chatbot_llm

        self.assertIsNone(_chatbot_llm())
        chat_groq.assert_not_called()


class AdminChatbotReportTests(TestCase):
    def test_readonly_sql_returns_product_report_rows(self):
        from .services.admin_reporting import _execute_readonly_report, _report_schema

        product = Product.objects.create(
            name='Report Product',
            price=250,
            mrp=300,
            is_active=True,
        )
        _, allowed_columns = _report_schema()

        columns, rows, truncated = _execute_readonly_report(
            f'SELECT id, name, price FROM {Product._meta.db_table} WHERE id = {product.id}',
            allowed_columns,
        )

        self.assertEqual(columns, ['id', 'name', 'price'])
        self.assertEqual(rows[0][1], 'Report Product')
        self.assertFalse(truncated)

    def test_readonly_sql_rejects_unapproved_customer_data(self):
        from .services.admin_reporting import (
            AdminReportError,
            _execute_readonly_report,
            _report_schema,
        )

        _, allowed_columns = _report_schema()

        with self.assertRaises(AdminReportError):
            _execute_readonly_report(
                f'SELECT shipping_address FROM {Order._meta.db_table}',
                allowed_columns,
            )

    def test_readonly_sql_rejects_write_statements(self):
        from .services.admin_reporting import (
            AdminReportError,
            _execute_readonly_report,
            _report_schema,
        )

        _, allowed_columns = _report_schema()

        with self.assertRaises(AdminReportError):
            _execute_readonly_report(
                f'DELETE FROM {Product._meta.db_table}',
                allowed_columns,
            )

    def test_admin_report_generates_sql_executes_it_and_summarizes_results(self):
        from langchain_core.messages import AIMessage
        from langchain_core.runnables import RunnableLambda
        from .services.admin_reporting import generate_admin_sql_report

        product = Product.objects.create(
            name='Executive Report Product',
            price=125,
            mrp=150,
            is_active=True,
        )
        responses = iter([
            f'SELECT id, name, price FROM {Product._meta.db_table} WHERE id = {product.id}',
            'The product is active in the catalog at Rs. 125.',
        ])
        llm = RunnableLambda(lambda prompt: AIMessage(content=next(responses)))

        report = generate_admin_sql_report('Report product price', llm)

        self.assertIn('The product is active in the catalog at Rs. 125.', report)
        self.assertIn('name: Executive Report Product', report)
        self.assertIn('price: 125', report)

    @patch('store.services.admin_reporting.generate_admin_sql_report')
    @patch('store.views._chatbot_llm')
    def test_admin_questions_use_database_reports(self, get_llm, generate_report):
        from types import SimpleNamespace
        from .views import chatbot_reply

        admin_request = SimpleNamespace(
            user=SimpleNamespace(is_authenticated=True, is_staff=True),
        )
        get_llm.return_value = object()
        generate_report.return_value = 'Sales report from SQL'

        reply = chatbot_reply('How many products are active?', admin_request)

        self.assertEqual(reply, 'Sales report from SQL')
        generate_report.assert_called_once_with(
            'How many products are active?',
            get_llm.return_value,
        )


class CashfreeCallbackUrlTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.path = '/payment/success/?order_id=ORD-TEST'

    @override_settings(CASHFREE_CALLBACK_BASE_URL='')
    def test_http_request_omits_callback_url(self):
        request = self.factory.get('/checkout/', secure=False)

        self.assertEqual(
            cashfree_service.build_callback_url(request, self.path), ''
        )

    @override_settings(CASHFREE_CALLBACK_BASE_URL='')
    def test_https_request_returns_callback_url(self):
        request = self.factory.get('/checkout/', secure=True)

        self.assertEqual(
            cashfree_service.build_callback_url(request, self.path),
            f'https://testserver{self.path}',
        )

    @override_settings(CASHFREE_CALLBACK_BASE_URL='https://shop.example.com/')
    def test_configured_base_url_is_used(self):
        request = self.factory.get('/checkout/', secure=False)

        self.assertEqual(
            cashfree_service.build_callback_url(request, self.path),
            f'https://shop.example.com{self.path}',
        )

    @override_settings(CASHFREE_CALLBACK_BASE_URL='')
    def test_forwarded_https_protocol_is_trusted(self):
        request = self.factory.get(
            '/checkout/', HTTP_X_FORWARDED_PROTO='https, http'
        )

        self.assertEqual(
            cashfree_service.build_callback_url(request, self.path),
            f'https://testserver{self.path}',
        )


class CashfreeRefundTests(SimpleTestCase):
    @patch('store.services.cashfree.requests.post')
    def test_create_refund_posts_expected_payload(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {'cf_refund_id': '55', 'refund_status': 'SUCCESS'},
        )

        data = cashfree_service.create_refund(
            order_id='CF-ORDER-1',
            amount=Decimal('12.50'),
            refund_id='RF-1',
            note='Cancelled order refund',
        )

        self.assertEqual(
            post.call_args.args[0],
            f'{cashfree_service.api_base_url()}/orders/CF-ORDER-1/refunds',
        )
        self.assertEqual(
            post.call_args.kwargs['json'],
            {
                'refund_id': 'RF-1',
                'refund_amount': 12.5,
                'refund_note': 'Cancelled order refund',
            },
        )
        self.assertEqual(data['cf_refund_id'], '55')

    @patch('store.services.cashfree.requests.post')
    def test_create_refund_error_raises_cashfree_error(self, post):
        post.return_value = SimpleNamespace(
            status_code=400,
            json=lambda: {'message': 'Invalid refund amount'},
            text='',
        )

        with self.assertRaises(cashfree_service.CashfreeError):
            cashfree_service.create_refund(
                order_id='CF-ORDER-1', amount=Decimal('12.50')
            )

    @patch('store.services.cashfree.requests.get')
    def test_fetch_refund_matches_cashfree_reference(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                'refunds': [
                    {'refund_id': 'RF-OTHER', 'cf_refund_id': '56'},
                    {'refund_id': 'RF-1', 'cf_refund_id': '55', 'refund_status': 'SUCCESS'},
                ],
            },
        )

        refund = cashfree_service.fetch_refund('CF-ORDER-1', '55')

        self.assertEqual(refund['refund_status'], 'SUCCESS')
        self.assertEqual(
            get.call_args.args[0],
            f'{cashfree_service.api_base_url()}/orders/CF-ORDER-1/refunds',
        )

    def test_refund_status_normalization(self):
        self.assertEqual(
            cashfree_service.normalize_refund_status('SUCCESS'), 'completed'
        )
        self.assertEqual(
            cashfree_service.normalize_refund_status('PENDING'), 'pending'
        )
        self.assertEqual(
            cashfree_service.normalize_refund_status('REJECTED'), 'failed'
        )
        self.assertEqual(
            cashfree_service.normalize_refund_status('SOMETHING_NEW'),
            'processing',
        )


class OrderCancellationTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='cancel@example.com',
            email='cancel@example.com',
            password='testpass123',
        )
        self.product = Product.objects.create(
            name='Cancellable Watch',
            price=Decimal('500.00'),
            mrp=Decimal('600.00'),
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='CANCEL-001',
            price=Decimal('500.00'),
            mrp=Decimal('600.00'),
            stock=4,
        )
        self.store = Store.objects.create(
            manager_name='Cancellation Store',
            email='cancel-store@example.com',
            phone='9999999999',
            address='1 Store Street',
            store_id='CANCELSTORE',
            is_active=True,
        )
        StoreInventory.objects.create(
            store=self.store,
            variant=self.variant,
            sku='CANCEL-001',
            quantity=4,
        )
        self.order = self._create_order()
        self.client.force_login(self.user)

    def _create_order(self, **overrides):
        values = {
            'user': self.user,
            'order_number': 'ORD-CANCEL-1',
            'total_amount': Decimal('500.00'),
            'status': 'allocated',
            'payment_status': 'completed',
            'payment_method': 'prepaid',
            'cashfree_order_id': 'CF-ORDER-1',
            'assigned_store': self.store,
            'allocated_at': timezone.now(),
            'customer_name': 'Cancel Tester',
            'customer_mobile': '9999999999',
            'shipping_address': '1 Test Street',
            'shipping_city': 'Mumbai',
            'shipping_state': 'Maharashtra',
            'shipping_zipcode': '400001',
        }
        values.update(overrides)
        order = Order.objects.create(**values)
        OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=self.variant,
            quantity=1,
            price=Decimal('500.00'),
            mrp=Decimal('600.00'),
            sku='CANCEL-001',
        )
        return order

    @patch('store.services.cashfree.requests.post')
    def test_customer_cancel_initiates_refund_and_restores_stock(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                'cf_refund_id': 'RF123',
                'refund_status': 'PENDING',
            },
        )

        response = self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.assertRedirects(
            response,
            reverse('order_success', args=[self.order.order_number]),
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertIsNotNone(self.order.cancelled_at)
        self.assertIsNone(self.order.assigned_store)
        self.assertIsNone(self.order.allocated_at)
        self.assertEqual(self.order.refund_status, 'pending')
        self.assertEqual(self.order.refund_amount, Decimal('500.00'))
        self.assertEqual(self.order.refund_reference, 'RF123')
        self.assertTrue(
            self.order.tracking_history.filter(status='cancelled').exists()
        )

        inventory = StoreInventory.objects.get(
            store=self.store, variant=self.variant
        )
        self.assertEqual(inventory.quantity, 5)

        refund_payload = post.call_args.kwargs['json']
        self.assertEqual(refund_payload['refund_amount'], 500.0)
        self.assertTrue(refund_payload['refund_id'].startswith('RF'))
        self.assertEqual(
            post.call_args.args[0],
            f'{cashfree_service.api_base_url()}/orders/CF-ORDER-1/refunds',
        )

    @patch('store.services.cashfree.requests.post')
    def test_successful_refund_marks_order_refund_completed(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                'cf_refund_id': 'RF-SUCCESS',
                'refund_status': 'SUCCESS',
            },
        )

        self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.refund_status, 'completed')
        self.assertEqual(self.order.refund_reference, 'RF-SUCCESS')

    @patch('store.services.cashfree.requests.post')
    def test_cancelled_order_cannot_be_allocated_again(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {'refund_status': 'PENDING', 'cf_refund_id': 'RF-1'},
        )
        self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        from .allocation import allocate_order_to_store
        from .admin_dashboard_views import _release_and_allocate_order

        with self.assertRaisesRegex(ValueError, 'is cancelled'):
            allocate_order_to_store(self.order, self.store)
        with self.assertRaisesRegex(ValueError, 'is cancelled'):
            _release_and_allocate_order(self.order, self.store)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertIsNone(self.order.assigned_store_id)
        self.assertEqual(
            StoreInventory.objects.get(
                store=self.store, variant=self.variant
            ).quantity,
            5,
        )

    def test_cashfree_refund_sync_updates_pending_refund(self):
        from io import StringIO
        from django.core.management import call_command

        self.order.status = 'cancelled'
        self.order.cancelled_at = timezone.now()
        self.order.refund_status = 'pending'
        self.order.refund_reference = 'RF-1'
        self.order.save(update_fields=[
            'status', 'cancelled_at', 'refund_status', 'refund_reference',
        ])
        output = StringIO()

        with patch(
            'store.management.commands.sync_cashfree_refunds.fetch_refund',
            return_value={'refund_status': 'SUCCESS'},
        ) as fetch:
            call_command('sync_cashfree_refunds', stdout=output)

        fetch.assert_called_once_with('CF-ORDER-1', 'RF-1')
        self.order.refresh_from_db()
        self.assertEqual(self.order.refund_status, 'completed')
        self.assertEqual(self.order.status, 'cancelled')
        self.assertIn('1 updated', output.getvalue())

    @patch('store.services.cashfree.requests.post')
    def test_cod_order_cancel_skips_refund(self, post):
        self.order.payment_method = 'cod'
        self.order.payment_status = 'pending'
        self.order.cashfree_order_id = ''
        self.order.save(update_fields=[
            'payment_method', 'payment_status', 'cashfree_order_id',
        ])

        self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.refund_status, 'not_applicable')
        self.assertIsNone(self.order.refund_amount)
        post.assert_not_called()

    @patch('store.services.cashfree.requests.post')
    def test_refund_failure_keeps_order_cancelled(self, post):
        import requests

        post.side_effect = requests.RequestException('Cashfree is down')

        self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.refund_status, 'failed')
        self.assertTrue(self.order.refund_reference)

    @patch('store.views._fetch_cashfree_order_status')
    @patch('store.services.cashfree.requests.post')
    def test_late_payment_after_cancellation_initiates_refund(
        self, post, status_lookup
    ):
        self.order.status = 'cancelled'
        self.order.payment_status = 'pending'
        self.order.refund_status = 'not_applicable'
        self.order.cancelled_at = timezone.now()
        self.order.save(update_fields=[
            'status', 'payment_status', 'refund_status', 'cancelled_at',
        ])
        status_lookup.return_value = {'orderStatus': 'PAID'}
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                'cf_refund_id': 'RF-LATE',
                'refund_status': 'PENDING',
            },
        )

        response = self.client.get(
            reverse('payment_success'),
            {'order_id': self.order.cashfree_order_id},
        )

        self.assertRedirects(
            response,
            reverse('order_success', args=[self.order.order_number]),
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'cancelled')
        self.assertEqual(self.order.payment_status, 'completed')
        self.assertEqual(self.order.refund_status, 'pending')
        self.assertEqual(self.order.refund_reference, 'RF-LATE')
        post.assert_called_once()

    def test_shipped_order_cannot_be_cancelled(self):
        self.order.status = 'shipped'
        self.order.shipping_status = 'picked_up'
        self.order.save(update_fields=['status', 'shipping_status'])

        self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'shipped')
        self.assertIsNone(self.order.cancelled_at)

    def test_profile_orders_shows_cancel_option_for_active_order(self):
        response = self.client.get(reverse('profile_orders'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            reverse('cancel_order', args=[self.order.order_number]),
        )
        self.assertContains(response, 'Cancel Order')

    def test_profile_orders_hides_cancel_option_for_shipped_order(self):
        self.order.status = 'shipped'
        self.order.shipping_status = 'picked_up'
        self.order.save(update_fields=['status', 'shipping_status'])

        response = self.client.get(reverse('profile_orders'))

        self.assertNotContains(
            response,
            reverse('cancel_order', args=[self.order.order_number]),
        )

    def test_cancel_requires_post(self):
        response = self.client.get(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.assertEqual(response.status_code, 405)

    def test_other_customer_cannot_cancel_order(self):
        other_user = User.objects.create_user(
            username='other@example.com',
            email='other@example.com',
            password='testpass123',
        )
        self.client.force_login(other_user)

        response = self.client.post(
            reverse('cancel_order', args=[self.order.order_number])
        )

        self.assertEqual(response.status_code, 404)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'allocated')