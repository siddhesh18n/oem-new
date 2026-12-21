"""Tests for the Integrations Management module."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import requests
from django.contrib.auth.models import Permission
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from .api_key_models import APIKeyAuditLog
from .integration_models import Integration, IntegrationConfiguration, IntegrationConnectionLog
from .integration_services import seed_catalog

User = get_user_model()


class MockResponse:
    def __init__(self, status_code=200, text='', payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@override_settings(API_KEYS_ENCRYPTION_KEY='integration-unit-test-key')
class IntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user('integration-staff', password='pass', is_staff=True)
        cls.superuser = User.objects.create_superuser('integration-root', password='pass')
        cls.customer = User.objects.create_user('integration-customer', password='pass')

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.env_file = Path(self.temp_dir.name) / '.env'
        self.env_file.write_text('KEEP_ME=unchanged\nDEBUG=False\n', encoding='utf-8')
        override = override_settings(API_KEYS_ENV_FILE=str(self.env_file))
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.staff)

    def _create_integration(self, name='Custom API', slug='custom-api', fields=None):
        fields = fields or [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True,
             'secret': True, 'env': '', 'default': '', 'help': '', 'choices': [], 'placeholder': ''},
            {'key': 'api_endpoint', 'label': 'API Endpoint', 'type': 'url', 'required': True,
             'secret': False, 'env': '', 'default': '', 'help': '', 'choices': [], 'placeholder': ''},
        ]
        return Integration.objects.create(
            name=name, slug=slug, category='custom', provider='Custom',
            status='active', environment='development', fields_config=fields,
        )

    def _set_config(self, integration, key, value):
        return IntegrationConfiguration.objects.create(
            integration=integration, configuration_key=key, encrypted_value=value,
            environment='development',
        )

    # ── Pages & status accuracy ───────────────────────────────────────────

    def test_list_page_seeds_catalog_without_fake_connected_status(self):
        response = self.client.get(reverse('adm_integrations'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Shopify')
        self.assertContains(response, 'STPL SMS')
        self.assertContains(response, 'Shiprocket')
        self.assertGreaterEqual(Integration.objects.count(), 30)
        # A saved configuration alone must never produce a green connected card.
        self.assertNotContains(response, 'integration-card connected')
        self.assertContains(response, 'Not Tested')

    def test_detail_page_never_contains_raw_secret(self):
        integration = self._create_integration()
        self._set_config(integration, 'api_key', 'super-secret-value')
        self._set_config(integration, 'api_endpoint', 'https://api.example.com')
        response = self.client.get(reverse('adm_integration_detail', args=[integration.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'super-secret-value', response.content)
        self.assertContains(response, '••')

    def test_customer_cannot_access_pages_or_api(self):
        self.client.force_login(self.customer)
        # Server-rendered pages redirect non-staff users to login; JSON denies with 403.
        self.assertIn(self.client.get(reverse('adm_integrations')).status_code, (302, 403))
        self.assertEqual(self.client.get(reverse('api_admin_integrations')).status_code, 403)

    # ── CRUD & encryption ─────────────────────────────────────────────────

    def test_create_update_credentials_and_encryption_at_rest(self):
        payload = {
            'name': 'New Marketplace', 'provider': 'Example Co', 'category': 'sales',
            'description': 'Test', 'api_endpoint': 'https://api.example.com',
            'environment': 'development', 'status': 'active',
            'fields_config': [
                {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True, 'secret': True},
            ],
        }
        response = self.client.post(
            reverse('api_admin_integrations'), data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        integration = Integration.objects.get(slug='new-marketplace')

        response = self.client.post(
            reverse('api_admin_integration_credentials', args=[integration.id]),
            data=json.dumps({'values': {'api_key': 'plaintext-secret'}}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('plaintext-secret', json.dumps(response.json()))

        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT encrypted_value FROM store_integrationconfiguration '
                'WHERE integration_id = %s AND configuration_key = %s',
                [integration.id, 'api_key'],
            )
            stored = cursor.fetchone()[0]
        self.assertNotIn('plaintext-secret', stored)
        self.assertTrue(stored.startswith('gAAAAA'))

        config = IntegrationConfiguration.objects.get(integration=integration, configuration_key='api_key')
        self.assertEqual(config.encrypted_value, 'plaintext-secret')

        # Blank values keep the existing credential.
        response = self.client.put(
            reverse('api_admin_integration_credentials', args=[integration.id]),
            data=json.dumps({'values': {'api_key': ''}}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        config.refresh_from_db()
        self.assertEqual(config.encrypted_value, 'plaintext-secret')

        response = self.client.delete(
            reverse('api_admin_integration_credentials', args=[integration.id]),
            data=json.dumps({'keys': ['api_key']}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(IntegrationConfiguration.objects.filter(integration=integration).exists())

    def test_reveal_requires_explicit_permission(self):
        integration = self._create_integration()
        self._set_config(integration, 'api_key', 'reveal-me')
        url = reverse('api_admin_integration_credentials_reveal', args=[integration.id])
        body = json.dumps({'configuration_key': 'api_key', 'purpose': 'copy'})
        response = self.client.post(url, data=body, content_type='application/json')
        self.assertEqual(response.status_code, 403)

        self.staff.user_permissions.add(Permission.objects.get(codename='reveal_integrationconfig'))
        self.client.force_login(self.staff)
        response = self.client.post(url, data=body, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['value'], 'reveal-me')
        self.assertTrue(APIKeyAuditLog.objects.filter(action='copied').exists())

    # ── Connection testing ────────────────────────────────────────────────

    def test_test_connection_classifies_and_logs_results(self):
        integration = self._create_integration()
        self._set_config(integration, 'api_key', 'test-key')
        self._set_config(integration, 'api_endpoint', 'http://localhost/verify')
        url = reverse('api_admin_integration_test', args=[integration.id])

        with patch('store.integration_services.requests.get',
                   return_value=MockResponse(200, '{"ok":true}')):
            response = self.client.post(url, data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['connection_status'], 'success')

        with patch('store.integration_services.requests.get',
                   return_value=MockResponse(401, '{"message":"Invalid API key"}')):
            response = self.client.post(url, data='{}', content_type='application/json')
        self.assertEqual(response.json()['connection_status'], 'invalid_key')

        with patch('store.integration_services.requests.get',
                   side_effect=requests.exceptions.Timeout()):
            response = self.client.post(url, data='{}', content_type='application/json')
        self.assertEqual(response.json()['connection_status'], 'server_error')
        self.assertEqual(IntegrationConnectionLog.objects.filter(integration=integration).count(), 3)

    def test_stpl_connection_requires_api_key(self):
        seed_catalog()
        integration = Integration.objects.get(slug='stpl-sms')
        self._set_config(integration, 'username', 'smartping-user')
        self._set_config(integration, 'password', 'smartping-password')
        self._set_config(integration, 'sender_header', 'TESTSMS')
        url = reverse('api_admin_integration_test', args=[integration.id])

        with patch('store.integration_services.requests.post') as mocked:
            response = self.client.post(url, data='{}', content_type='application/json')

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['connection_status'], 'missing_config')
        self.assertEqual(body['detail_message'], 'Configuration missing: API Key.')
        mocked.assert_not_called()

        detail = self.client.get(reverse('adm_integration_detail', args=[integration.slug]))
        self.assertContains(detail, 'Missing:</strong> API Key')

    def test_cashfree_connection_test_uses_read_only_probe(self):
        from .services.cashfree import normalize_api_base_url

        self.assertEqual(
            normalize_api_base_url('https://test.cashfree.com/api/v1', 'development'),
            'https://sandbox.cashfree.com/pg',
        )
        self.assertEqual(
            normalize_api_base_url('https://test.cashfree.com/api/v1', 'production'),
            'https://api.cashfree.com/pg',
        )
        self.assertEqual(
            normalize_api_base_url('https://api.cashfree.com/pg', 'development'),
            'https://sandbox.cashfree.com/pg',
        )

        seed_catalog()
        integration = Integration.objects.get(slug='cashfree')
        integration.api_endpoint = 'https://test.cashfree.com/api/v1'
        integration.save(update_fields=['api_endpoint'])
        self._set_config(integration, 'app_id', 'test-app-id')
        self._set_config(integration, 'secret_key', 'test-secret')
        url = reverse('api_admin_integration_test', args=[integration.id])

        with patch(
            'store.services.cashfree.requests.get',
            return_value=MockResponse(
                404,
                '{"code":"order_not_found","message":"Order Reference Id does not exist"}',
            ),
        ) as mocked, patch(
            'store.integration_services.env_manager.validate_target_url',
            side_effect=lambda target, environment='development': target,
        ):
            response = self.client.post(url, data='{}', content_type='application/json')

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['connection_status'], 'success')
        self.assertIn('accepted', body['message'])
        self.assertEqual(
            mocked.call_args.args[0],
            'https://sandbox.cashfree.com/pg/orders/cf_connection_check',
        )

        with patch(
            'store.services.cashfree.requests.get',
            return_value=MockResponse(401, '{"message":"authentication Failed"}'),
        ) as mocked, patch(
            'store.integration_services.env_manager.validate_target_url',
            side_effect=lambda target, environment='development': target,
        ):
            response = self.client.post(url, data='{}', content_type='application/json')

        body = response.json()
        self.assertEqual(body['connection_status'], 'invalid_key')
        self.assertIn('rejected', body['message'])
        self.assertIn('HTTP 401', body['message'])

    def test_missing_configuration_reports_configuration_missing(self):
        integration = self._create_integration()
        url = reverse('api_admin_integration_test', args=[integration.id])
        response = self.client.post(url, data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['connection_status'], 'missing_config')

    # ── .env adapter ──────────────────────────────────────────────────────

    def test_env_import_and_sync_preserve_unrelated_variables(self):
        self.env_file.write_text(
            'KEEP_ME=unchanged\nSTPL_API_KEY=env-secret\nSTPL_SENDER_ID=TESTSMS\n',
            encoding='utf-8',
        )
        seed_catalog()
        response = self.client.post(reverse('api_admin_integrations_import_env'),
                                    data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        integration = Integration.objects.get(slug='stpl-sms')
        config = IntegrationConfiguration.objects.get(
            integration=integration, configuration_key='api_key'
        )
        self.assertEqual(config.encrypted_value, 'env-secret')

        response = self.client.post(
            reverse('api_admin_integration_credentials', args=[integration.id]),
            data=json.dumps({'values': {'api_key': 'updated-secret'}}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        content = self.env_file.read_text(encoding='utf-8')
        self.assertIn('STPL_API_KEY=updated-secret', content)
        self.assertNotIn('env-secret', content)
        self.assertIn('KEEP_ME=unchanged', content)
        config.refresh_from_db()
        self.assertEqual(config.encrypted_value, 'updated-secret')

    # ── Status & deletion ─────────────────────────────────────────────────

    def test_deleted_catalog_integration_is_not_reseeded(self):
        seed_catalog()
        integration = Integration.objects.get(slug='shiprocket')
        # Use the service so the audit marker is written exactly as in the UI.
        from .integration_services import delete_integration
        delete_integration(self.staff, integration)
        seed_catalog()
        self.assertFalse(Integration.objects.filter(slug='shiprocket').exists())

    def test_status_and_delete_integration(self):
        integration = self._create_integration()
        self._set_config(integration, 'api_key', 'secret')
        url = reverse('api_admin_integration_status', args=[integration.id])
        response = self.client.patch(url, data=json.dumps({'status': 'inactive'}),
                                     content_type='application/json')
        self.assertEqual(response.status_code, 200)
        integration.refresh_from_db()
        self.assertEqual(integration.status, 'inactive')

        response = self.client.delete(reverse('api_admin_integration_detail', args=[integration.id]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Integration.objects.filter(pk=integration.pk).exists())
        self.assertFalse(IntegrationConfiguration.objects.filter(integration_id=integration.pk).exists())
