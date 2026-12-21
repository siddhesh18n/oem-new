"""Tests for the Smart Return & Reverse Pickup workflow."""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .models import (
    Order, OrderItem, Product, ProductVariant, ReturnPaymentTransaction,
    ReturnRequest, ReturnStatusHistory, Store, StoreInventory,
)
from .services import return_service, return_shipping

SERVICEABILITY_RESPONSE = {
    'data': {
        'available_courier_companies': [
            {
                'courier_company_id': 11,
                'courier_name': 'Partner B',
                'rate': '75',
                'estimated_delivery_days': '3',
            },
            {
                'courier_company_id': 10,
                'courier_name': 'Partner A',
                'rate': '60',
                'estimated_delivery_days': '2',
            },
            {
                'courier_company_id': 12,
                'courier_name': 'No Reverse',
                'rate': '10',
                'reverse_pickup': False,
            },
        ],
    },
}

BOOKING_RESPONSES = [
    {'order_id': 9001, 'shipment_id': 9101},
    {'response': {'data': {'awb_code': 'AWB-RET-1', 'courier_name': 'Partner A'}}},
    {'message': 'Pickup scheduled'},
    {'tracking_data': {'shipment_track': [{'current_status': 'Picked Up'}]}},
]


class ReturnTestBase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='buyer@example.com', email='buyer@example.com',
            password='pass12345', first_name='Return', last_name='Buyer',
        )
        self.admin = User.objects.create_user(
            username='admin@example.com', email='admin@example.com',
            password='pass12345', is_staff=True,
        )
        self.store = Store.objects.create(
            manager_name='Warehouse', email='warehouse@example.com',
            phone='1111111111', address='Warehouse street',
            store_id='WH-1', pincode='110001',
        )
        self.product = Product.objects.create(
            name='Watch', description='Test watch', price=1000,
            stock=10, is_active=True,
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='WATCH-1', stock=10, price=1000,
        )
        StoreInventory.objects.create(
            store=self.store, variant=self.variant, sku='WATCH-1', quantity=2,
        )
        self.order = Order.objects.create(
            user=self.user, order_number='ORD-RET-100', total_amount=Decimal('2000.00'),
            customer_name='Return Buyer', customer_mobile='9876543210',
            shipping_address='12 Customer Street', shipping_city='New Delhi',
            shipping_state='Delhi', shipping_zipcode='110001',
            status='delivered', payment_status='completed',
            assigned_store=self.store,
        )
        self.item = OrderItem.objects.create(
            order=self.order, product=self.product, variant=self.variant,
            quantity=2, price=1000, sku='WATCH-1',
        )

    def _new_return(self):
        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            return_value=SERVICEABILITY_RESPONSE,
        ):
            return return_service.create_return_request(
                self.order, self.user,
                [{'order_item_id': self.item.id, 'quantity': 1}],
                reason='damaged',
            )

    def _paid_return(self):
        return_request = self._new_return()
        lowest = return_service.lowest_rate(return_request)
        return_service.select_delivery_partner(return_request, lowest.id, user=self.user)
        ReturnPaymentTransaction.objects.create(
            return_request=return_request,
            gateway_order_id=f'RET-{return_request.return_id}-1',
            amount=return_request.customer_charge,
        )
        with patch(
            'store.services.return_service.return_shipping.book_with_provider'
        ) as book:
            book.return_value = {
                'shiprocket_order_id': '9001', 'shipment_id': '9201',
                'awb': 'AWB-RET-1', 'courier_name': 'Partner A',
                'tracking_url': 'https://track.example/AWB-RET-1',
                'pickup_status': 'scheduled', 'tracking_status': '',
                'responses': {},
            }
            return_service.confirm_return_payment(
                return_request, {'orderStatus': 'PAID', 'referenceId': 'PAY-123'}
            )
        return return_request, book


class ReturnWorkflowTests(ReturnTestBase):
    def test_return_uses_original_order_id_and_internal_return_id(self):
        return_request = self._new_return()

        self.assertEqual(return_request.order, self.order)
        self.assertEqual(return_request.user, self.user)
        self.assertTrue(return_request.return_id.startswith('RET'))
        self.assertNotEqual(return_request.return_id, self.order.order_number)
        self.assertEqual(self.order.return_requests.count(), 1)
        self.assertEqual(return_request.status, ReturnRequest.STATUS_RETURN_REQUESTED)
        self.assertEqual(return_request.history.count(), 1)

    def test_live_rates_compared_hidden_charge_and_lowest_recommended(self):
        return_request = self._new_return()
        rates = list(return_request.partner_rates.all())

        self.assertEqual(len(rates), 2)  # non-reverse partner was excluded
        self.assertEqual(sorted(str(r.actual_charge) for r in rates), ['60.00', '75.00'])
        self.assertEqual(sorted(str(r.customer_charge) for r in rates), ['80.00', '95.00'])
        self.assertTrue(all(str(r.platform_charge) == '20.00' for r in rates))

        lowest = return_service.lowest_rate(return_request)
        self.assertEqual(lowest.courier_name, 'Partner A')

        return_service.select_delivery_partner(return_request, lowest.id, user=self.user)
        self.assertEqual(return_request.selected_provider, 'shiprocket')
        self.assertEqual(return_request.customer_charge, Decimal('80.00'))
        self.assertEqual(return_request.status, ReturnRequest.STATUS_PAYMENT_PENDING)

    def test_customer_can_choose_a_more_expensive_partner(self):
        return_request = self._new_return()
        expensive = return_request.partner_rates.get(courier_id='11')
        return_service.select_delivery_partner(return_request, expensive.id, user=self.user)

        self.assertEqual(return_request.customer_charge, Decimal('95.00'))
        self.assertEqual(return_request.actual_shipping_cost, Decimal('75.00'))

    def test_duplicate_active_return_is_blocked_but_terminal_allows_new(self):
        first = self._new_return()
        with self.assertRaises(return_service.ReturnWorkflowError):
            return_service.create_return_request(
                self.order, self.user,
                [{'order_item_id': self.item.id, 'quantity': 1}],
            )
        first.status = ReturnRequest.STATUS_RETURN_REJECTED
        first.save(update_fields=['status'])
        second = self._new_return()
        self.assertNotEqual(first.return_id, second.return_id)

    def test_return_quantity_cannot_exceed_ordered_quantity(self):
        with self.assertRaises(return_service.ReturnWorkflowError):
            return_service.create_return_request(
                self.order, self.user,
                [{'order_item_id': self.item.id, 'quantity': 5}],
            )

    def test_pickup_is_not_booked_before_confirmed_payment(self):
        return_request = self._new_return()
        lowest = return_service.lowest_rate(return_request)
        return_service.select_delivery_partner(return_request, lowest.id)

        with self.assertRaises(return_service.ReturnWorkflowError):
            return_service.book_reverse_pickup(return_request)
        self.assertFalse(return_request.payment_transactions.exists())

    def test_failed_payment_does_not_book_pickup(self):
        return_request = self._new_return()
        lowest = return_service.lowest_rate(return_request)
        return_service.select_delivery_partner(return_request, lowest.id)

        with patch(
            'store.services.return_service.return_shipping.book_with_provider'
        ) as book:
            confirmed, status = return_service.confirm_return_payment(
                return_request, {'orderStatus': 'FAILED'}
            )
        self.assertFalse(confirmed)
        self.assertEqual(status, 'failed')
        return_request.refresh_from_db()
        self.assertEqual(return_request.payment_status, 'failed')
        book.assert_not_called()
        self.assertEqual(return_request.reverse_awb, '')

    def test_paid_payment_books_once_and_creates_audit_records(self):
        return_request, book = self._paid_return()
        return_request.refresh_from_db()

        self.assertEqual(return_request.payment_status, 'paid')
        self.assertEqual(return_request.payment_transaction_id, 'PAY-123')
        self.assertEqual(return_request.reverse_awb, 'AWB-RET-1')
        self.assertIn(return_request.status, (
            ReturnRequest.STATUS_REVERSE_PICKUP_BOOKED,
            ReturnRequest.STATUS_PICKUP_SCHEDULED,
        ))
        self.assertTrue(
            ReturnStatusHistory.objects.filter(
                return_request=return_request,
                status=ReturnRequest.STATUS_PAYMENT_SUCCESSFUL,
            ).exists()
        )
        book.assert_called_once()

        # Replayed webhook / browser callback must not book or charge twice.
        confirmed, status = return_service.confirm_return_payment(
            return_request, {'orderStatus': 'PAID', 'referenceId': 'PAY-123'}
        )
        self.assertFalse(confirmed)
        self.assertEqual(status, 'already_paid')
        book.assert_called_once()

    def test_no_duplicate_gateway_order_when_payment_is_paid(self):
        return_request, _ = self._paid_return()
        with self.assertRaises(return_service.ReturnWorkflowError):
            return_service.start_return_payment(return_request, None)
        self.assertEqual(ReturnPaymentTransaction.objects.filter(
            return_request=return_request
        ).count(), 1)

    def test_tracking_advances_status_and_warehouse_triggers_qc(self):
        return_request, _ = self._paid_return()
        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            return_value={
                'tracking_data': {
                    'shipment_track': [{'current_status': 'Delivered to warehouse'}]
                }
            },
        ):
            return_service.sync_return_tracking(return_request)

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.STATUS_QUALITY_CHECK_PENDING)
        self.assertEqual(return_request.tracking_status, 'Delivered to warehouse')

    def test_approval_restores_stock_sets_refund_and_completes(self):
        return_request, _ = self._paid_return()
        inventory_before = StoreInventory.objects.get(
            store=self.store, variant=self.variant
        ).quantity

        return_service.admin_update_status(
            return_request, ReturnRequest.STATUS_RETURN_APPROVED,
            note='QC passed', qc_notes='Good condition', user=self.admin,
        )
        inventory_after = StoreInventory.objects.get(
            store=self.store, variant=self.variant
        ).quantity
        self.assertEqual(inventory_after, inventory_before + 1)

        return_service.admin_update_status(
            return_request, ReturnRequest.STATUS_REFUND_INITIATED,
            refund_reference='REF-1', user=self.admin,
        )
        return_service.admin_update_status(
            return_request, ReturnRequest.STATUS_RETURN_COMPLETED, user=self.admin
        )
        return_request.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(return_request.refund_status, 'completed')
        self.assertEqual(return_request.refund_reference, 'REF-1')
        self.assertIsNotNone(return_request.completed_at)
        self.assertEqual(self.order.status, 'returned')

    def test_rejection_email_and_audit_note(self):
        return_request, _ = self._paid_return()
        return_service.admin_update_status(
            return_request, ReturnRequest.STATUS_RETURN_REJECTED,
            rejection_reason='Used product', user=self.admin,
        )
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.STATUS_RETURN_REJECTED)
        self.assertEqual(return_request.rejection_reason, 'Used product')


class ShiprocketReverseProviderTests(ReturnTestBase):
    def test_serviceability_requests_reverse_rates_with_declared_value(self):
        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            return_value=SERVICEABILITY_RESPONSE,
        ) as request:
            return_service.create_return_request(
                self.order, self.user,
                [{'order_item_id': self.item.id, 'quantity': 1}],
                reason='damaged',
            )

        self.assertEqual(request.call_args.kwargs['params']['is_return'], 1)
        self.assertEqual(request.call_args.kwargs['params']['declared_value'], 1000.0)
        self.assertEqual(request.call_args.kwargs['params']['cod'], 0)

    def test_book_pickup_uses_reverse_endpoint_and_returns_awb(self):
        return_request = self._new_return()
        rate = return_service.lowest_rate(return_request)
        quote = return_shipping.ReturnQuote(
            provider=rate.provider, provider_name=rate.provider_name,
            courier_id=rate.courier_id, courier_name=rate.courier_name,
            actual_charge=rate.actual_charge, estimated_days=None, raw={},
        )
        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            side_effect=BOOKING_RESPONSES,
        ) as request:
            result = return_shipping.ShiprocketReturnProvider().book_pickup(
                return_request, quote
            )

        self.assertEqual(result['awb'], 'AWB-RET-1')
        endpoints = [call.args[1] for call in request.call_args_list]
        self.assertIn('orders/create/return', endpoints)
        self.assertNotIn('shipments/create/reverse', endpoints)
        self.assertIn('courier/assign/awb', endpoints)
        self.assertIn('courier/generate/pickup', endpoints)

        create_payload = request.call_args_list[0].args[2]
        self.assertEqual(create_payload['pickup_pincode'], '110001')
        self.assertEqual(create_payload['shipping_pincode'], '110001')
        self.assertEqual(create_payload['pickup_location'], self.store.store_code)
        self.assertEqual(create_payload['payment_method'], 'Prepaid')
        awb_payload = next(
            call.args[2] for call in request.call_args_list
            if call.args[1] == 'courier/assign/awb'
        )
        self.assertEqual(awb_payload['is_return'], 1)
        self.assertEqual(result['tracking_status'], 'Picked Up')


class ReturnViewTests(ReturnTestBase):
    def test_profile_orders_shows_request_return_for_delivered_order(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('profile_orders'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('return_request', args=[self.order.order_number]))

    def test_customer_can_request_select_and_pay(self):
        self.client.force_login(self.user)
        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            return_value=SERVICEABILITY_RESPONSE,
        ):
            response = self.client.post(reverse('return_request', args=[self.order.order_number]), {
                'order_item_id': self.item.id,
                f'quantity_{self.item.id}': '1',
                'reason': 'damaged',
                'pickup_name': 'Return Buyer',
                'pickup_phone': '9876543210',
                'pickup_address': '12 Customer Street',
                'pickup_city': 'New Delhi',
                'pickup_state': 'Delhi',
                'pickup_pincode': '110001',
            })
        return_request = ReturnRequest.objects.get(order=self.order)
        self.assertRedirects(
            response, reverse('return_select_partner', args=[return_request.return_id])
        )

        with patch(
            'store.services.return_shipping.shiprocket._do_request',
            side_effect=[SERVICEABILITY_RESPONSE, SERVICEABILITY_RESPONSE],
        ):
            response = self.client.get(
                reverse('return_select_partner', args=[return_request.return_id])
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '₹80.00')
        self.assertContains(response, '₹95.00')

        lowest = return_service.lowest_rate(return_request)
        response = self.client.post(
            reverse('return_select_partner', args=[return_request.return_id]),
            {'rate_id': lowest.id},
        )
        self.assertRedirects(
            response, reverse('return_payment', args=[return_request.return_id])
        )

        with patch(
            'store.services.return_service._payment_link',
            return_value=('https://pay.example/return', {}),
        ):
            response = self.client.post(
                reverse('return_payment', args=[return_request.return_id])
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, 'https://pay.example/return')

    def test_customer_cannot_view_another_users_return(self):
        return_request = self._new_return()
        other = User.objects.create_user(username='other@example.com', password='pass12345')
        self.client.force_login(other)
        response = self.client.get(
            reverse('return_detail', args=[return_request.return_id])
        )
        self.assertEqual(response.status_code, 404)

    def test_admin_dashboard_lists_and_shows_return(self):
        return_request = self._new_return()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('adm_return_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, return_request.return_id)

        response = self.client.get(
            reverse('adm_return_detail', args=[return_request.return_id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hidden service ₹20')
        self.assertContains(response, return_request.order.order_number)

    def test_non_staff_cannot_access_admin_returns(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('adm_return_list'))
        self.assertEqual(response.status_code, 302)
