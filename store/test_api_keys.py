"""Tests for the Admin API Key Management feature."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .api_key_models import APIKeyAuditLog, APIKeyConfig
from .services import env_manager

User = get_user_model()


class _MockResponse:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


@override_settings(API_KEYS_ENCRYPTION_KEY='unit-test-master-key')
class APIKeyManagementTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env_file = Path(self.tmp.name) / '.env'
        self.env_file.write_text('KEEP_ME=unchanged\nDEBUG=False\n', encoding='utf-8')
        env_settings = override_settings(API_KEYS_ENV_FILE=str(self.env_file))
        env_settings.enable()
        self.addCleanup(env_settings.disable)

        self.staff = User.objects.create_user('admin', password='AdminPass123!', is_staff=True)
        self.superuser = User.objects.create_superuser('root', password='AdminPass123!')
        self.customer = User.objects.create_user('customer', password='CustomerPass123!')
        self.client.force_login(self.staff)

    def _payload(self, **overrides):
        payload = {
            'name': 'Payment Gateway',
            'provider': 'cashfree',
            'api_key': 'appid-secret-value-123',
            'api_secret': 'supersecretvalue456',
            'api_url': 'https://sandbox.cashfree.com/pg',
            'environment': 'development',
            'is_active': True,
            'description': 'Primary payments',
            'env_sync_enabled': True,
        }
        payload.update(overrides)
        return payload

    def _create(self, **overrides):
        return self.client.post(
            reverse('api_admin_api_keys'),
            data=json.dumps(self._payload(**overrides)),
            content_type='application/json',
        )

    # ── Access control ───────────────────────────────────────────────────
    def test_anonymous_and_customer_are_denied(self):
        self.client.logout()
        response = self.client.get(reverse('api_admin_api_keys'))
        self.assertIn(response.status_code, (302, 403))

        self.client.force_login(self.customer)
        response = self.client.get(reverse('api_admin_api_keys'))
        self.assertEqual(response.status_code, 403)

    def test_admin_pages_require_staff(self):
        self.client.force_login(self.customer)
        response = self.client.get(reverse('adm_api_key_list'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_reveal_requires_permission(self):
        config = APIKeyConfig.objects.create(name='Payments', provider='cashfree', api_key='abcdef123456')
        url = reverse('api_admin_api_key_reveal', args=[config.pk])

        response = self.client.post(url, json.dumps({'field': 'api_key'}), content_type='application/json')
        self.assertEqual(response.status_code, 403)

        permission = Permission.objects.get(codename='reveal_apikeyconfig')
        self.staff.user_permissions.add(permission)
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_login(self.staff)

        response = self.client.post(url, json.dumps({'field': 'api_key'}), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['value'], 'abcdef123456')
        self.assertTrue(APIKeyAuditLog.objects.filter(action='revealed', config=config).exists())

    # ── CRUD ────────────────────────────────────────────────────────────
    def test_create_lists_detail_update_and_delete(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.content)
        config = APIKeyConfig.objects.get(name='Payment Gateway')

        # Encrypted at rest; plaintext never stored in the DB column.
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute('SELECT api_secret FROM store_apikeyconfig WHERE id = %s', [config.pk])
            stored_secret = cursor.fetchone()[0]
        self.assertNotIn('supersecretvalue456', stored_secret)
        self.assertTrue(stored_secret.startswith('gAAAAA'))

        listing = self.client.get(reverse('api_admin_api_keys')).json()
        self.assertEqual(len(listing['results']), 1)
        self.assertNotIn('supersecretvalue456', json.dumps(listing))
        self.assertNotIn('appid-secret-value-123', json.dumps(listing))
        self.assertTrue(listing['results'][0]['secrets']['api_secret']['configured'])

        detail = self.client.get(reverse('api_admin_api_key_detail', args=[config.pk])).json()['config']
        self.assertEqual(detail['name'], 'Payment Gateway')
        self.assertNotIn('supersecretvalue456', json.dumps(detail))

        page = self.client.get(reverse('adm_api_key_detail', args=[config.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'supersecretvalue456', page.content)

        patch_response = self.client.patch(
            reverse('api_admin_api_key_detail', args=[config.pk]),
            json.dumps({'description': 'Updated description', 'environment': 'production', 'api_secret': ''}),
            content_type='application/json',
        )
        self.assertEqual(patch_response.status_code, 200, patch_response.content)
        config.refresh_from_db()
        self.assertEqual(config.description, 'Updated description')
        self.assertEqual(config.environment, 'production')
        self.assertEqual(config.api_secret, 'supersecretvalue456')

        status_response = self.client.patch(
            reverse('api_admin_api_key_status', args=[config.pk]),
            json.dumps({'is_active': False}), content_type='application/json',
        )
        self.assertEqual(status_response.status_code, 200)
        config.refresh_from_db()
        self.assertFalse(config.is_active)

        delete_response = self.client.delete(reverse('api_admin_api_key_detail', args=[config.pk]))
        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(APIKeyConfig.objects.filter(pk=config.pk).exists())
        self.assertTrue(APIKeyAuditLog.objects.filter(action='deleted').exists())

    def test_validation_errors(self):
        response = self.client.post(
            reverse('api_admin_api_keys'),
            json.dumps({'name': '', 'provider': 'unknown', 'api_url': 'not a url'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertIn('name', errors)
        self.assertIn('provider', errors)
        self.assertIn('api_url', errors)

    def test_duplicate_names_rejected(self):
        self.assertEqual(self._create().status_code, 201)
        response = self._create()
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.json()['errors'])

    # ── .env integration ────────────────────────────────────────────────
    def test_env_update_preserves_unrelated_variables(self):
        response = self._create()
        self.assertEqual(response.status_code, 201)
        content = self.env_file.read_text(encoding='utf-8')
        self.assertIn('KEEP_ME=unchanged', content)
        self.assertIn('DEBUG=False', content)
        self.assertIn('CASHFREE_APP_ID=', content)
        self.assertIn('CASHFREE_SECRET_KEY=', content)
        values = env_manager.read_env_variables(self.env_file)
        self.assertEqual(values['CASHFREE_APP_ID'], 'appid-secret-value-123')
        self.assertEqual(values['CASHFREE_SECRET_KEY'], 'supersecretvalue456')
        self.assertEqual(values['KEEP_ME'], 'unchanged')

        env_response = self.client.get(reverse('api_admin_api_key_env'))
        self.assertEqual(env_response.status_code, 200)
        metadata = env_response.json()['variables']['CASHFREE_SECRET_KEY']
        self.assertTrue(metadata['configured'])
        self.assertNotIn('supersecretvalue456', json.dumps(env_response.json()))

    def test_delete_can_purge_only_mapped_variables(self):
        self._create()
        config = APIKeyConfig.objects.get()
        response = self.client.delete(
            reverse('api_admin_api_key_detail', args=[config.pk]) + '?purge_env=true'
        )
        self.assertEqual(response.status_code, 200)
        values = env_manager.read_env_variables(self.env_file)
        self.assertEqual(values.get('KEEP_ME'), 'unchanged')
        self.assertFalse(values.get('CASHFREE_SECRET_KEY'))

    # ── Connection testing ──────────────────────────────────────────────
    def test_connection_test_success_and_masked_failure(self):
        config = APIKeyConfig.objects.create(
            name='Custom', provider='custom', api_key='abcdef123456',
            api_url='https://127.0.0.1:8443/hook',
        )
        url = reverse('api_admin_api_key_test', args=[config.pk])
        with patch('store.api_key_services.requests.get', return_value=_MockResponse(200, {'ok': True})):
            response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], 'Connection Successful')

        with patch('store.api_key_services.requests.get',
                   return_value=_MockResponse(401, {'message': 'invalid abcdef123456 token'})):
            failed = self.client.post(url)
        self.assertEqual(failed.status_code, 200)
        body = json.dumps(failed.json())
        self.assertIn('Connection Failed', body)
        self.assertNotIn('abcdef123456', body)
        config.refresh_from_db()
        self.assertEqual(config.last_test_status, 'failed')

    def test_cashfree_connection_test_accepts_authenticated_probe(self):
        config = APIKeyConfig.objects.create(
            name='Cashfree Integration', provider='cashfree',
            api_key='test-app-id', api_secret='test-secret',
            api_url='https://test.cashfree.com/api/v1',
            environment='development',
        )
        url = reverse('api_admin_api_key_test', args=[config.pk])

        with patch(
            'store.services.cashfree.requests.get',
            return_value=_MockResponse(
                404, {'code': 'order_not_found', 'message': 'Order Reference Id does not exist'}
            ),
        ) as mocked, patch(
            'store.api_key_services.env_manager.validate_target_url',
            side_effect=lambda target, environment='development': target,
        ):
            response = self.client.post(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], 'Connection Successful')
        self.assertEqual(
            mocked.call_args.args[0],
            'https://sandbox.cashfree.com/pg/orders/cf_connection_check',
        )
        config.refresh_from_db()
        self.assertEqual(config.last_test_status, 'success')

        with patch(
            'store.services.cashfree.requests.get',
            return_value=_MockResponse(401, {'message': 'authentication Failed'}),
        ), patch(
            'store.api_key_services.env_manager.validate_target_url',
            side_effect=lambda target, environment='development': target,
        ):
            failed = self.client.post(url)

        self.assertIn('Connection Failed', json.dumps(failed.json()))
        self.assertIn('rejected', failed.json()['detail_message'])

    def test_import_from_env_is_additive(self):
        from django.core.management import call_command
        self.env_file.write_text(
            'KEEP_ME=unchanged\nCASHFREE_APP_ID=existing-app\nCASHFREE_SECRET_KEY=existing-secret\n',
            encoding='utf-8',
        )
        with patch('sys.stdout.write'):
            call_command('import_api_keys_from_env')
        config = APIKeyConfig.objects.get(name='Cashfree Integration')
        self.assertEqual(config.api_secret, 'existing-secret')
        self.assertEqual(config.env_api_key, 'CASHFREE_APP_ID')
        self.assertEqual(env_manager.read_env_variables(self.env_file)['KEEP_ME'], 'unchanged')

        with patch('sys.stdout.write'):
            call_command('import_api_keys_from_env')
        self.assertEqual(APIKeyConfig.objects.count(), 1)

    def test_existing_env_integrations_are_displayed(self):
        self.env_file.write_text(
            'KEEP_ME=unchanged\n'
            'CASHFREE_APP_ID=existing-app\nCASHFREE_SECRET_KEY=existing-secret\n'
            'SHIPROCKET_EMAIL=ops@example.com\nSHIPROCKET_PASSWORD=ship-secret\n'
            'TWILIO_ACCOUNT_SID=AC123\nTWILIO_AUTH_TOKEN=twilio-secret\n'
            'GROQ_API_KEY=groq-secret\n'
            'EMAIL_HOST_USER=mail@example.com\nEMAIL_HOST_PASSWORD=mail-secret\n',
            encoding='utf-8',
        )
        page = self.client.get(reverse('adm_api_key_list'))
        self.assertEqual(page.status_code, 200)
        names = [config.name for config in page.context['configs']]
        self.assertIn('Cashfree Integration', names)
        self.assertIn('Shiprocket Integration', names)
        self.assertIn('Twilio Integration', names)
        self.assertIn('Groq AI Integration', names)
        self.assertIn('SMTP / Email Integration', names)
        self.assertContains(page, 'Cashfree Integration')
        self.assertNotIn(b'existing-secret', page.content)

        # Manual import is idempotent.
        response = self.client.post(reverse('api_admin_api_key_import_env'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['created'], [])
        self.assertEqual(APIKeyConfig.objects.count(), 5)

    def test_unsafe_endpoint_rejected(self):
        config = APIKeyConfig.objects.create(
            name='Unsafe', provider='custom', api_url='http://169.254.169.254/latest/meta-data',
            environment='production',
        )
        response = self.client.post(reverse('api_admin_api_key_test', args=[config.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Connection Failed', json.dumps(response.json()))
