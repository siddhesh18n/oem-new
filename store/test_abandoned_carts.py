"""Regression tests for the admin Abandoned Carts page logic."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import admin_dashboard_views
from .models import Cart, Product

User = get_user_model()


class AbandonedCartsPageTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('admin', password='AdminPass123!', is_staff=True)
        self.customer_a = User.objects.create_user('alice', email='alice@example.com', password='Pass12345!')
        self.customer_b = User.objects.create_user('bob', email='bob@example.com', password='Pass12345!')
        self.client.force_login(self.staff)

        self.product_a = Product.objects.create(name='Watch A', price=Decimal('1000.00'), mrp=Decimal('1200.00'))
        self.product_b = Product.objects.create(name='Watch B', price=Decimal('500.00'), mrp=Decimal('600.00'))

        self.cart_a1 = Cart.objects.create(user=self.customer_a, product=self.product_a, quantity=2, status='abandoned')
        self.cart_a2 = Cart.objects.create(user=self.customer_b, product=self.product_b, quantity=1, status='abandoned')
        self.cart_a3 = Cart.objects.create(user=self.customer_a, product=self.product_b, quantity=3, status='abandoned')

    def test_groups_by_customer_before_pagination_with_correct_totals(self):
        response = self.client.get(reverse('adm_abandoned_carts'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total'], 2)
        self.assertEqual(len(response.context['abandoned_carts']), 2)

        rows = {row['customer_name']: row for row in response.context['abandoned_carts']}
        alice = rows['alice']
        self.assertEqual(alice['total_items'], 5)
        self.assertEqual(alice['total_value'], Decimal('3500.00'))
        # Link points to one of Alice's carts, and the detail page shows all of them.
        self.assertIn(alice['id'], (self.cart_a1.id, self.cart_a3.id))

    def test_search_by_cart_id(self):
        cart_id = f'CART-{self.cart_a2.id:06d}'
        response = self.client.get(reverse('adm_abandoned_carts'), {'q': cart_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total'], 1)
        self.assertEqual(response.context['abandoned_carts'][0]['customer_name'], 'bob')
        self.assertContains(response, cart_id)

    def test_invalid_page_is_handled(self):
        response = self.client.get(reverse('adm_abandoned_carts'), {'page': 'abc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page'], 1)

    def test_detail_shows_all_carts_for_customer(self):
        response = self.client.get(reverse('adm_abandoned_cart_detail', args=[self.cart_a1.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['cart_items']), 2)
        self.assertEqual(response.context['total'], Decimal('3500.00'))
        self.assertContains(response, f'CART-{self.cart_a1.id:06d}')

    def test_page_is_not_cached(self):
        response = self.client.get(reverse('adm_abandoned_carts'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertContains(response, 'abandoned_carts.js')

    def test_live_refresh_returns_fragment_only(self):
        response = self.client.get(reverse('adm_abandoned_carts_refresh'), {'q': 'alice'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        data = response.json()
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['page'], 1)
        self.assertIn('CART-', data['html'])
        self.assertIn('alice', data['html'])
        self.assertNotIn('<html', data['html'].lower())

    def test_live_refresh_detects_newly_abandoned_cart(self):
        carol = User.objects.create_user('carol', email='carol@example.com', password='Pass12345!')
        stale_cart = Cart.objects.create(
            user=carol, product=self.product_a, quantity=1, status='active'
        )
        threshold = admin_dashboard_views.ABANDONMENT_THRESHOLD_MINUTES
        Cart.objects.filter(id=stale_cart.id).update(
            updated_at=timezone.now() - timedelta(minutes=threshold + 5)
        )

        response = self.client.get(reverse('adm_abandoned_carts_refresh'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['total'], 3)
        stale_cart.refresh_from_db()
        self.assertEqual(stale_cart.status, 'abandoned')

    def test_live_refresh_requires_staff(self):
        self.client.logout()
        response = self.client.get(reverse('adm_abandoned_carts_refresh'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])
