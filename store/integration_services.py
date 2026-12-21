"""Business logic for the admin Integrations Management module.

All credential reads/writes, encryption, ``.env`` synchronisation, audit logging
and provider connection tests live here. Serializers and views never handle raw
secrets except through the explicit, permission-gated reveal action.
"""

import logging
import smtplib
import socket
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from .api_key_models import APIKeyAuditLog
from .api_key_services import audit as write_audit
from .api_key_services import is_api_key_admin
from .integration_catalog import CATALOG, CATEGORY_LABELS, CATALOG_BY_SLUG, fields_for
from .integration_models import (
    CATEGORY_CHOICES, ENVIRONMENT_CHOICES, FIELD_TYPE_CHOICES,
    INTEGRATION_STATUS_CHOICES, Integration, IntegrationConfiguration,
    IntegrationConnectionLog,
)
from .services import env_manager
from .services.cashfree import normalize_api_base_url, verify_credentials
from .services.credential_crypto import mask_secret
from .utils_slug import unique_slug

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 8
EDITABLE_FIELDS = {
    'name', 'category', 'provider', 'logo', 'description', 'status',
    'environment', 'api_endpoint', 'fields_config',
}
ENV_NAME_PATTERN = __import__('re').compile(r'^[A-Z][A-Z0-9_]*$')
LOGO_NAME_PATTERN = __import__('re').compile(r'^[A-Za-z0-9 ._-]{1,80}$')
FIELD_KEY_PATTERN = __import__('re').compile(r'^[a-z][a-z0-9_]{1,60}$')

RESULT_LABELS = {
    'success': 'Connection Successful',
    'auth_failed': 'Authentication Failed',
    'invalid_key': 'Invalid API Key',
    'server_error': 'API Server Not Responding',
    'missing_config': 'Configuration Missing',
    'failed': 'Connection Failed',
}


class IntegrationError(Exception):
    """Raised for recoverable business-logic failures."""


# ── Helpers ────────────────────────────────────────────────────────────────

def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _sanitize(message, values=None, limit=300):
    """Remove any configured secret value from a message before storing it."""
    text = ' '.join(str(message or '').split())
    for value in (values or {}).values():
        value = str(value or '')
        if len(value) >= 3:
            text = text.replace(value, '***')
    return text[:limit]


def _validate_logo(value):
    value = str(value or '').strip()
    if not value:
        return ''
    if value.startswith('/') or value.startswith('data:image/'):
        return value
    parsed = urlparse(value)
    if parsed.scheme in ('http', 'https') and parsed.netloc:
        return value
    if LOGO_NAME_PATTERN.match(value):
        return value
    raise DjangoValidationError('Enter a logo URL, a /static/ path, or an icon name.')


def _validate_endpoint(value):
    value = str(value or '').strip()
    if not value:
        return ''
    if '://' not in value:
        raise DjangoValidationError('API endpoint must be an http(s) URL.')
    try:
        URLValidator(schemes=['http', 'https'])(value)
    except DjangoValidationError:
        raise DjangoValidationError('API endpoint must be a valid http(s) URL.')
    parsed = urlparse(value)
    if parsed.username or parsed.password:
        raise DjangoValidationError('API endpoint must not contain embedded credentials.')
    return value


def _normalise_fields_config(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        import json
        try:
            raw = json.loads(raw or '[]')
        except (ValueError, TypeError):
            raise DjangoValidationError('Configuration fields must be valid JSON.')
    if not isinstance(raw, list):
        raise DjangoValidationError('Configuration fields must be a list.')
    if len(raw) > 30:
        raise DjangoValidationError('A maximum of 30 configuration fields is allowed.')

    cleaned = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise DjangoValidationError('Each configuration field must be an object.')
        key = str(item.get('key') or '').strip().lower().replace('-', '_').replace(' ', '_')
        label = str(item.get('label') or '').strip()[:120]
        field_type = str(item.get('type') or 'text').strip().lower()
        env_name = str(item.get('env') or '').strip().upper()
        if not FIELD_KEY_PATTERN.match(key):
            raise DjangoValidationError(f'Invalid configuration field key: {key or "(blank)"}')
        if key in seen:
            raise DjangoValidationError(f'Duplicate configuration field: {key}')
        if not label:
            raise DjangoValidationError(f'Add a label for field {key}.')
        if field_type not in dict(FIELD_TYPE_CHOICES):
            raise DjangoValidationError(f'Unsupported field type: {field_type}')
        if env_name and not ENV_NAME_PATTERN.match(env_name):
            raise DjangoValidationError(f'Invalid environment variable name: {env_name}')
        seen.add(key)
        choices = item.get('choices') or []
        if isinstance(choices, str):
            choices = [part.strip() for part in choices.split(',') if part.strip()]
        cleaned.append({
            'key': key,
            'label': label,
            'type': field_type,
            'required': _as_bool(item.get('required')),
            'secret': _as_bool(item.get('secret')),
            'env': env_name,
            'default': str(item.get('default') or '')[:500],
            'help': str(item.get('help') or '')[:300],
            'choices': [str(choice)[:120] for choice in choices][:30],
            'placeholder': str(item.get('placeholder') or '')[:200],
        })
    return cleaned


# ── Seeding & serialization ────────────────────────────────────────────────

def seed_catalog(request=None):
    """Create catalogue integrations that are missing. Never overwrites edits."""
    created = []
    deleted_slugs = set(
        APIKeyAuditLog.objects.filter(action='deleted', details__integration__isnull=False)
        .values_list('details__integration', flat=True)
    )
    for index, entry in enumerate(CATALOG):
        if Integration.objects.filter(slug=entry['slug']).exists():
            continue
        # Respect a deliberate deletion instead of resurrecting the card later.
        if entry['slug'] in deleted_slugs:
            continue
        sort_order = list(CATEGORY_LABELS).index(entry['category']) * 100 + index
        integration = Integration.objects.create(
            name=entry['name'],
            slug=entry['slug'],
            category=entry['category'],
            provider=entry['provider'],
            logo=entry.get('logo', ''),
            logo_text=entry.get('logo_text', ''),
            logo_icon=entry.get('logo_icon', 'fas fa-plug'),
            logo_color=entry.get('logo_color', '#2563eb'),
            description=entry['description'],
            status='active',
            environment='development',
            api_endpoint=entry.get('api_endpoint', ''),
            fields_config=list(entry['fields']),
            is_custom=False,
            sort_order=sort_order,
            created_by=request.user if getattr(request, 'user', None) and request.user.is_authenticated else None,
        )
        created.append(integration.name)
    return created


def _stored_values(integration):
    values = {}
    for config in integration.configurations.filter(environment=integration.environment):
        values[config.configuration_key] = config.encrypted_value
    return values


def get_effective_values(integration):
    """Internal use only: DB values first, then legacy .env values/defaults.

    Never pass this dict to a response or template.
    """
    values = _stored_values(integration)
    env_values = env_manager.read_env_variables()
    for definition in fields_for(integration):
        key = definition['key']
        env_name = definition.get('env') or ''
        if not values.get(key) and env_name and env_values.get(env_name):
            values[key] = env_values[env_name]
        if not values.get(key) and definition.get('default'):
            values[key] = definition['default']
    if not values.get('api_endpoint') and integration.api_endpoint:
        values['api_endpoint'] = integration.api_endpoint
    values['environment'] = integration.environment
    return values


def env_status_for(integration):
    names = [definition['env'] for definition in fields_for(integration) if definition.get('env')]
    return env_manager.env_status(names)


def _latest_config_change(integration):
    """Newest moment that could have changed this integration's setup."""
    latest = integration.updated_at
    config_updated = (
        integration.configurations.order_by('-updated_at')
        .values_list('updated_at', flat=True)
        .first()
    )
    if config_updated and (latest is None or config_updated > latest):
        latest = config_updated
    return latest


def connection_summary(integration):
    """Actual state derived from configuration and saved test results only."""
    values = get_effective_values(integration)
    missing = [
        definition['label']
        for definition in fields_for(integration)
        if definition.get('required') and definition['key'] != 'environment'
        and not str(values.get(definition['key']) or '').strip()
    ]
    configured = not missing
    last_log = integration.connection_logs.first()
    latest_change = _latest_config_change(integration)
    if last_log and latest_change and last_log.tested_at < latest_change:
        # A result from before the latest credential/config edit no longer
        # describes the current setup, so ignore it for the live status.
        last_log = None

    if integration.status != 'active':
        state, label = 'disabled', 'Disabled'
    elif not configured:
        state, label = 'not_configured', 'Not Configured'
    elif last_log and last_log.connection_status == 'success':
        state, label = 'connected', 'Connected'
    elif last_log:
        state, label = 'failed', RESULT_LABELS.get(last_log.connection_status, 'Connection Failed')
    else:
        state, label = 'not_tested', 'Not Tested'

    return {
        'state': state,
        'label': label,
        'configured': configured,
        'missing_fields': missing,
        'last_tested_at': last_log.tested_at.isoformat() if last_log else None,
        'last_test_status': last_log.connection_status if last_log else '',
        'last_test_message': last_log.response_message if last_log else '',
    }


def serialize_integration(integration, request=None):
    """Public representation: masked values only, never raw credentials."""
    definitions = fields_for(integration)
    stored = _stored_values(integration)
    effective = get_effective_values(integration)
    env_state = env_status_for(integration)
    return {
        'id': integration.id,
        'name': integration.name,
        'slug': integration.slug,
        'category': integration.category,
        'category_display': CATEGORY_LABELS.get(integration.category, integration.category),
        'provider': integration.provider,
        'logo': integration.logo,
        'logo_text': integration.logo_text,
        'logo_icon': integration.logo_icon,
        'logo_color': integration.logo_color,
        'description': integration.description,
        'status': integration.status,
        'environment': integration.environment,
        'environment_display': dict(ENVIRONMENT_CHOICES).get(integration.environment, integration.environment),
        'api_endpoint': integration.api_endpoint,
        'is_custom': integration.is_custom,
        'created_at': integration.created_at.isoformat() if integration.created_at else None,
        'updated_at': integration.updated_at.isoformat() if integration.updated_at else None,
        'connection': connection_summary(integration),
        'fields': [
            {
                **definition,
                'masked': mask_secret(stored.get(definition['key'], '')),
                # Non-secret settings may be prefilled; secrets never are.
                'value': '' if definition.get('secret') else str(
                    effective.get(definition['key'], '')
                ),
                'configured': bool(stored.get(definition['key'], '')),
                'env_configured': bool(env_state.get(definition.get('env'), {}).get('configured')),
                'env_preview': env_state.get(definition.get('env'), {}).get('preview', ''),
            }
            for definition in definitions
        ],
        'can_reveal': can_reveal_secrets(request.user) if request else False,
    }


def serialize_log(log):
    return {
        'connection_status': log.connection_status,
        'status_label': RESULT_LABELS.get(log.connection_status, log.connection_status),
        'response_message': log.response_message,
        'http_status': log.http_status,
        'tested_at': log.tested_at.isoformat() if log.tested_at else None,
        'tested_by': (log.tested_by.get_full_name() or log.tested_by.username) if log.tested_by else 'System',
    }


# ── Authorization ──────────────────────────────────────────────────────────

def is_integration_admin(user):
    return is_api_key_admin(user)


def can_reveal_secrets(user):
    if not is_integration_admin(user):
        return False
    return bool(
        user.is_superuser
        or user.has_perm('store.reveal_integrationconfig')
        or user.has_perm('store.reveal_apikeyconfig')
    )


# ── Validation & CRUD ──────────────────────────────────────────────────────

def validate_integration_payload(payload, partial=False, instance=None):
    payload = payload or {}
    cleaned, errors = {}, {}

    def supplied(key):
        return key in payload

    if supplied('name') or not partial:
        name = str(payload.get('name') or '').strip()
        if not name:
            errors['name'] = 'Integration name is required.'
        elif len(name) > 120:
            errors['name'] = 'Integration name must be 120 characters or fewer.'
        elif Integration.objects.filter(name__iexact=name).exclude(pk=instance.pk if instance else None).exists():
            errors['name'] = 'An integration with this name already exists.'
        else:
            cleaned['name'] = name

    for key, choices in (
        ('category', list(dict(CATEGORY_CHOICES))),
        ('status', list(dict(INTEGRATION_STATUS_CHOICES))),
        ('environment', list(dict(ENVIRONMENT_CHOICES))),
    ):
        if supplied(key):
            value = str(payload.get(key) or '').strip()
            if value not in choices:
                errors[key] = f'Select a valid {key}.'
            else:
                cleaned[key] = value
        elif not partial:
            default = {'category': 'custom', 'status': 'active', 'environment': 'development'}[key]
            cleaned[key] = default

    for key in ('provider', 'description'):
        if supplied(key):
            cleaned[key] = str(payload.get(key) or '').strip()[:500 if key == 'provider' else 2000]
        elif not partial:
            cleaned[key] = ''

    if supplied('logo') or not partial:
        try:
            cleaned['logo'] = _validate_logo(payload.get('logo'))
        except DjangoValidationError as exc:
            errors['logo'] = ' '.join(exc.messages)

    if supplied('api_endpoint') or not partial:
        try:
            cleaned['api_endpoint'] = _validate_endpoint(payload.get('api_endpoint'))
        except DjangoValidationError as exc:
            errors['api_endpoint'] = ' '.join(exc.messages)

    if supplied('fields_config') or not partial:
        try:
            cleaned['fields_config'] = _normalise_fields_config(payload.get('fields_config'))
        except DjangoValidationError as exc:
            errors['fields_config'] = ' '.join(exc.messages)

    return cleaned, errors


@transaction.atomic
def create_integration(request, payload):
    cleaned, errors = validate_integration_payload(payload, partial=False)
    if errors:
        return None, errors
    slug = unique_slug(cleaned['name'], Integration)
    integration = Integration.objects.create(
        **cleaned, slug=slug, is_custom=True,
        sort_order=list(CATEGORY_LABELS).index(cleaned['category']) * 100 + 500,
        created_by=request.user if getattr(request, 'user', None) and request.user.is_authenticated else None,
    )
    write_audit(request, 'created', config_name=integration.name, details={
        'name': integration.name, 'status': integration.status,
    })
    return integration, {}


@transaction.atomic
def update_integration(request, integration, payload):
    cleaned, errors = validate_integration_payload(payload, partial=True, instance=integration)
    if errors:
        return None, errors
    changed = []
    for key, value in cleaned.items():
        if getattr(integration, key) != value:
            setattr(integration, key, value)
            changed.append(key)
    if changed:
        integration.save()
        write_audit(request, 'updated', config_name=integration.name, details={'fields': ', '.join(changed)})
    return integration, {}


def set_status(request, integration, status_value):
    status_value = str(status_value or '').strip().lower()
    if status_value not in dict(INTEGRATION_STATUS_CHOICES):
        raise IntegrationError('Status must be active or inactive.')
    previous = integration.status
    integration.status = status_value
    integration.save(update_fields=['status', 'updated_at'])
    action = 'activated' if status_value == 'active' else 'deactivated'
    if previous != status_value:
        write_audit(request, action, config_name=integration.name)
    return integration


@transaction.atomic
def delete_integration(request, integration):
    name = integration.name
    slug = integration.slug
    integration.delete()
    write_audit(request, 'deleted', config_name=name, details={'integration': slug})
    return {'name': name}


# ── Credentials ────────────────────────────────────────────────────────────

def _runtime_override(mapping):
    """Apply changed values to the running process with correct types."""
    env_manager.apply_runtime_config(mapping)
    typed = {}
    if 'EMAIL_PORT' in mapping:
        try:
            typed['EMAIL_PORT'] = int(mapping['EMAIL_PORT'])
        except (TypeError, ValueError):
            pass
    if 'EMAIL_USE_TLS' in mapping:
        typed['EMAIL_USE_TLS'] = _as_bool(mapping['EMAIL_USE_TLS'])
    for key, value in typed.items():
        setattr(settings, key, value)
    if any(name.startswith('SHIPROCKET') for name in mapping):
        try:
            from .services.shiprocket import clear_token_cache
            clear_token_cache()
        except Exception:
            logger.debug('Could not clear Shiprocket token cache.', exc_info=True)


def save_credentials(request, integration, payload):
    """Create/update encrypted credential rows and optionally sync legacy .env."""
    payload = payload or {}
    values = payload.get('values') if isinstance(payload.get('values'), dict) else payload
    definitions = {definition['key']: definition for definition in fields_for(integration)}
    unknown = [key for key in values if key not in definitions and key != 'environment']
    if unknown:
        return None, {'values': f'Unknown configuration field(s): {", ".join(sorted(unknown)[:5])}'}

    environment = str(payload.get('environment') or integration.environment)
    if environment not in dict(ENVIRONMENT_CHOICES):
        return None, {'environment': 'Select a valid environment.'}

    sync_env = _as_bool(payload.get('sync_env'), True)
    changed, env_mapping = [], {}
    for key, raw_value in values.items():
        if key == 'environment':
            continue
        value = str(raw_value or '').strip()
        if not value:
            # Blank means "keep the existing credential", matching the API Key module.
            continue
        definition = definitions[key]
        config, _ = IntegrationConfiguration.objects.update_or_create(
            integration=integration,
            configuration_key=key,
            environment=environment,
            defaults={
                'encrypted_value': value,
                'env_variable': definition.get('env', ''),
            },
        )
        changed.append(key)
        if sync_env and definition.get('env'):
            env_mapping[definition['env']] = value

    warning = ''
    if env_mapping:
        try:
            env_manager.update_env_variables(env_mapping)
            _runtime_override(env_mapping)
        except Exception as exc:
            warning = f'Credentials saved, but the .env update failed: {_sanitize(exc, values)}'
            write_audit(request, 'env_failed', config_name=integration.name,
                        details={'error': 'Environment file update failed'})

    if changed:
        write_audit(request, 'secret_updated', config_name=integration.name,
                    details={'fields': ', '.join(sorted(changed))})
    return {'fields': sorted(changed), 'warning': warning}, {}


def delete_credentials(request, integration, payload):
    payload = payload or {}
    definitions = {definition['key']: definition for definition in fields_for(integration)}
    all_keys = _as_bool(payload.get('all'))
    keys = payload.get('keys') or ([payload.get('configuration_key')] if payload.get('configuration_key') else [])
    if isinstance(keys, str):
        keys = [keys]
    keys = [str(key) for key in keys if key in definitions]
    if not keys and not all_keys:
        return None, {'configuration_key': 'Select at least one valid configuration field.'}
    if all_keys:
        keys = list(definitions)

    environment = str(payload.get('environment') or integration.environment)
    purge_env = _as_bool(payload.get('purge_env'))
    env_names = [
        definitions[key]['env'] for key in keys
        if purge_env and definitions[key].get('env')
    ]
    deleted, qs = [], integration.configurations.filter(configuration_key__in=keys)
    if not all_keys:
        qs = qs.filter(environment=environment)
    for config in qs:
        deleted.append(config.configuration_key)
        config.delete()

    if env_names:
        try:
            env_manager.delete_env_variables(env_names)
            env_manager.apply_runtime_config({name: '' for name in env_names})
        except Exception as exc:
            write_audit(request, 'env_failed', config_name=integration.name,
                        details={'error': 'Environment variable removal failed'})
            logger.warning('Could not purge env variables: %s', _sanitize(exc))

    if deleted:
        write_audit(request, 'updated', config_name=integration.name,
                    details={'fields': ', '.join(sorted(set(deleted)))})
    return {'fields': sorted(set(deleted)), 'env_removed': env_names if purge_env else []}, {}


def reveal_credential(request, integration, key, purpose='revealed'):
    if not can_reveal_secrets(request.user):
        raise IntegrationError('You are not authorized to reveal credentials.')
    definitions = {definition['key']: definition for definition in fields_for(integration)}
    if key not in definitions:
        raise IntegrationError('Unknown configuration field.')
    config = integration.configurations.filter(
        configuration_key=key, environment=integration.environment
    ).first()
    if config and config.encrypted_value:
        value = config.encrypted_value
    else:
        env_name = definitions[key].get('env')
        value = env_manager.read_env_variables().get(env_name, '') if env_name else ''
    if not value:
        raise IntegrationError('No saved value for this field.')
    write_audit(
        request, 'copied' if str(purpose).lower() == 'copy' else 'revealed',
        config_name=integration.name, details={'field': key},
    )
    return value


def detect_env_configs(integration=None):
    """Return env metadata only; raw values are never returned."""
    integrations = [integration] if integration else Integration.objects.exclude(is_custom=True)
    return {
        item.slug: {
            'name': item.name,
            'variables': env_status_for(item),
            'detected': any(
                info['configured'] for info in env_status_for(item).values()
            ),
        }
        for item in integrations
    }


@transaction.atomic
def import_env_configs(request=None):
    """Import detected .env values into encrypted DB rows (idempotent)."""
    created, skipped = [], []
    env_values = env_manager.read_env_variables()
    for entry in CATALOG:
        integration = Integration.objects.filter(slug=entry['slug']).first()
        if not integration:
            skipped.append(entry['name'])
            continue
        found = False
        for definition in entry['fields']:
            env_name = definition.get('env') or ''
            value = env_values.get(env_name, '')
            if not value:
                continue
            exists = integration.configurations.filter(
                configuration_key=definition['key'], environment=integration.environment
            ).exists()
            if exists:
                continue
            IntegrationConfiguration.objects.create(
                integration=integration,
                configuration_key=definition['key'],
                encrypted_value=value,
                environment=integration.environment,
                env_variable=env_name,
            )
            found = True
        if found:
            created.append(entry['name'])
    if created:
        write_audit(request, 'env_imported', config_name=', '.join(created)[:100],
                    details={'variables': len(created)})
    return {'created': created, 'skipped': skipped}


# ── Connection testing ─────────────────────────────────────────────────────

def _classify_response(response, values):
    code = getattr(response, 'status_code', 0)
    body = str(getattr(response, 'text', '') or '')[:1000]
    if 200 <= code < 300:
        return 'success', f'Provider responded successfully (HTTP {code}).', code
    if code in (401, 403):
        lowered = body.lower()
        if 'key' in lowered or 'token' in lowered:
            return 'invalid_key', f'The provider rejected the API key or token (HTTP {code}).', code
        return 'auth_failed', f'Authentication failed (HTTP {code}).', code
    if code >= 500:
        return 'server_error', f'Provider server error (HTTP {code}).', code
    return 'failed', f'Provider returned an unexpected response (HTTP {code}).', code


def _get(url, **kwargs):
    return requests.get(url, timeout=TIMEOUT_SECONDS, **kwargs)


def _post(url, **kwargs):
    return requests.post(url, timeout=TIMEOUT_SECONDS, **kwargs)


def _test_shiprocket(values, integration):
    endpoint = (values.get('api_endpoint') or integration.api_endpoint or '').rstrip('/')
    if not endpoint:
        return 'missing_config', 'API endpoint is not configured.', None
    env_manager.validate_target_url(endpoint, integration.environment)
    token = values.get('api_token') or ''
    if token:
        response = _get(endpoint + '/orders?per_page=1',
                        headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
    else:
        if not values.get('email') or not values.get('password'):
            return 'missing_config', 'Email/password or API token is required.', None
        response = _post(endpoint + '/auth/login', json={
            'email': values['email'], 'password': values['password'],
        })
    if response.status_code == 200 and token:
        return _classify_response(response, values)
    if response.status_code == 200 and 'token' in str(getattr(response, 'json', lambda: {})()):
        return 'success', 'Authentication succeeded and a token was returned.', 200
    return _classify_response(response, values)


def _test_cashfree(values, integration):
    app_id = str(values.get('app_id') or '').strip()
    secret = str(values.get('secret_key') or '').strip()
    if not app_id or not secret:
        return 'missing_config', 'App ID and Secret Key are required.', None
    endpoint = normalize_api_base_url(
        values.get('api_endpoint') or integration.api_endpoint,
        integration.environment,
    )
    env_manager.validate_target_url(endpoint, integration.environment)
    success, message, http_status = verify_credentials(
        app_id=app_id,
        secret=secret,
        base_url=endpoint,
        environment=integration.environment,
        api_version=getattr(settings, 'CASHFREE_API_VERSION', '2023-08-01'),
        timeout=TIMEOUT_SECONDS,
    )
    if success:
        return 'success', message, http_status
    if http_status in (401, 403):
        return 'invalid_key', message, http_status
    if http_status and http_status >= 500:
        return 'server_error', message, http_status
    return 'failed', message, http_status


def _test_twilio(values, integration):
    account_sid = values.get('account_sid') or ''
    if not account_sid:
        return 'missing_config', 'Account SID is required.', None
    endpoint = (values.get('api_endpoint') or integration.api_endpoint or '').rstrip('/')
    if not endpoint:
        return 'missing_config', 'API endpoint is not configured.', None
    env_manager.validate_target_url(endpoint, integration.environment)
    api_sid, api_secret = values.get('api_key_sid') or '', values.get('api_key_secret') or ''
    auth = (api_sid, api_secret) if api_sid and api_secret else (account_sid, values.get('auth_token') or '')
    if not auth[0] or not auth[1]:
        return 'missing_config', 'Auth Token or API Key SID/Secret is required.', None
    response = _get(f'{endpoint}/Accounts/{account_sid}.json', auth=auth)
    return _classify_response(response, values)


def _stpl_token_url(endpoint):
    """Build the SmartPing token endpoint from a base URL or full endpoint."""
    base = str(endpoint or '').strip().rstrip('/')
    if not base:
        base = 'https://pgapi.sparc.smartping.io/fe'
    if base.endswith('/api/v1/usermgmt/auth/token'):
        return base
    if base.endswith('/api/v1/usermgmt/auth'):
        return base + '/token'
    return base + '/api/v1/usermgmt/auth/token'


def _classify_stpl_response(response):
    code = getattr(response, 'status_code', 0)
    if code in (401, 403):
        return 'auth_failed', 'SmartPing rejected the username or password.', code
    if code >= 500:
        return 'server_error', f'SmartPing server error (HTTP {code}).', code
    try:
        payload = response.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        reported = payload.get('statusCode')
        description = str(payload.get('description') or payload.get('message') or '').strip()
        has_token = any(
            payload.get(key) for key in
            ('token', 'access_token', 'accessToken', 'authToken', 'jwt')
        )
        if has_token or reported in (0, 200):
            return 'success', 'SmartPing accepted the username and password.', code
        if reported is not None:
            detail = f' {description}' if description else ''
            return 'auth_failed', f'SmartPing rejected the username or password.{detail}', code
        if 'fail' in description.lower():
            return 'auth_failed', f'SmartPing rejected the username or password. {description}', code
    if 200 <= code < 300:
        # SmartPing may return a bare token body instead of JSON.
        return 'success', 'SmartPing accepted the username and password.', code
    return 'failed', f'SmartPing returned an unexpected response (HTTP {code}).', code


def _test_stpl(values, integration):
    """Verify STPL / SmartPing credentials against its token endpoint."""
    username = str(values.get('username') or '').strip()
    password = str(values.get('password') or '').strip()
    if not username or not password:
        message = 'STPL SmartPing requires an API username and password.'
        if values.get('api_key'):
            message += ' A standalone API key cannot authenticate.'
        return 'missing_config', message, None
    endpoint = values.get('api_endpoint') or integration.api_endpoint or ''
    token_url = _stpl_token_url(endpoint)
    env_manager.validate_target_url(token_url, integration.environment)
    response = _post(
        token_url,
        headers={'user': username, 'password': password, 'Accept': 'application/json'},
    )
    return _classify_stpl_response(response)


def _test_smtp(values, integration):
    host = values.get('smtp_host') or ''
    if not host or not values.get('username') or not values.get('password'):
        return 'missing_config', 'SMTP host, username and password are required.', None
    try:
        port = int(values.get('smtp_port') or 587)
    except (TypeError, ValueError):
        return 'missing_config', 'SMTP port must be a number.', None
    try:
        server = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
        try:
            server.ehlo()
            encryption = str(values.get('encryption') or 'tls').lower()
            if encryption == 'tls':
                server.starttls()
                server.ehlo()
            elif encryption == 'ssl':
                server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_SECONDS)
                server.ehlo()
            server.login(values['username'], values['password'])
        finally:
            try:
                server.quit()
            except Exception:
                pass
        return 'success', 'SMTP authentication succeeded.', None
    except smtplib.SMTPAuthenticationError:
        return 'auth_failed', 'SMTP authentication failed.', None
    except (socket.timeout, TimeoutError, OSError):
        return 'server_error', 'SMTP server is not responding.', None
    except Exception as exc:
        return 'failed', _sanitize(exc, values, 200), None


def _test_shopify(values, integration):
    domain = str(values.get('store_domain') or '').strip().lower()
    version = str(values.get('api_version') or '2024-10').strip() or '2024-10'
    if not domain:
        return 'missing_config', 'Shopify store domain is required.', None
    domain = domain.replace('https://', '').replace('http://', '').strip('/')
    url = f'https://{domain}/admin/api/{version}/shop.json'
    env_manager.validate_target_url(url, integration.environment)
    token = values.get('access_token') or ''
    if token:
        response = _get(url, headers={'X-Shopify-Access-Token': token, 'Accept': 'application/json'})
    elif values.get('api_key') and values.get('api_secret'):
        response = _get(url, auth=(values['api_key'], values['api_secret']))
    else:
        return 'missing_config', 'Access token or API key/secret is required.', None
    return _classify_response(response, values)


def _test_generic(values, integration):
    endpoint = str(values.get('api_endpoint') or integration.api_endpoint or '').strip()
    if not endpoint:
        return 'missing_config', 'API endpoint is not configured.', None
    env_manager.validate_target_url(endpoint, integration.environment)
    secret_keys = [
        key for key, value in values.items()
        if key != 'environment' and value and any(
            definition['key'] == key and definition.get('secret')
            for definition in fields_for(integration)
        )
    ]
    headers = {'Accept': 'application/json'}
    if secret_keys:
        secret = values[secret_keys[0]]
        headers['Authorization'] = f'Bearer {secret}'
        headers['X-API-Key'] = secret
    response = _get(endpoint, headers=headers)
    return _classify_response(response, values)


STRATEGIES = {
    'shiprocket': _test_shiprocket,
    'cashfree': _test_cashfree,
    'twilio': _test_twilio,
    'stpl': _test_stpl,
    'smtp': _test_smtp,
    'shopify': _test_shopify,
    'generic': _test_generic,
}


def test_connection(integration, request=None):
    """Verify credentials against the real provider and persist the result."""
    values = get_effective_values(integration)
    definitions = fields_for(integration)
    missing = [
        definition['label'] for definition in definitions
        if definition.get('required') and definition['key'] != 'environment'
        and not str(values.get(definition['key']) or '').strip()
    ]
    if missing:
        status, message, http_status = (
            'missing_config',
            'Configuration missing: ' + ', '.join(missing[:5]) + '.',
            None,
        )
    else:
        definition = CATALOG_BY_SLUG.get(integration.slug)
        strategy_name = (definition or {}).get('test', 'generic')
        strategy = STRATEGIES.get(strategy_name, _test_generic)
        try:
            status, message, http_status = strategy(values, integration)
        except ValueError as exc:
            status, message, http_status = 'failed', str(exc), None
        except requests.exceptions.Timeout:
            status, message, http_status = 'server_error', 'API server is not responding (timeout).', None
        except requests.exceptions.ConnectionError:
            status, message, http_status = 'server_error', 'API server is not responding.', None
        except requests.exceptions.RequestException as exc:
            status, message, http_status = 'failed', _sanitize(exc, values, 200), None
        except Exception as exc:
            logger.warning('Integration test failed for %s: %s', integration.slug, type(exc).__name__)
            status, message, http_status = 'failed', _sanitize(exc, values, 200), None

    message = _sanitize(message, values)
    log = IntegrationConnectionLog.objects.create(
        integration=integration,
        connection_status=status,
        response_message=message,
        http_status=http_status,
        tested_at=timezone.now(),
        tested_by=request.user if getattr(request, 'user', None) and request.user.is_authenticated else None,
    )
    write_audit(request, 'tested', config_name=integration.name, details={
        'result': status,
        'reason': message[:200],
    })
    return {
        'success': status == 'success',
        'connection_status': status,
        'status_label': RESULT_LABELS.get(status, 'Connection Failed'),
        'message': message,
        'http_status': http_status,
        'tested_at': log.tested_at.isoformat(),
    }
