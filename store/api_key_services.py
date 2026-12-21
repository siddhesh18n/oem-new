"""Business logic for Admin API Key Management.

All credential encryption, .env synchronisation, validation, audit logging and
connection testing happens here so views/serializers stay thin. Nothing in this
module returns raw secrets except :func:`reveal_secret`, which is gated by an
explicit Django permission and written to the audit log.
"""

import logging
import re
import smtplib
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from .api_key_models import (
    APIKeyAuditLog, APIKeyConfig, ENVIRONMENT_CHOICES, PROVIDER_CHOICES,
    PROVIDER_DEFAULT_URLS, PROVIDER_ENV_DEFAULTS, SECRET_FIELDS,
)
from .services import env_manager
from .services.cashfree import normalize_api_base_url, verify_credentials
from .services.credential_crypto import mask_secret
from .store_access import is_store_scoped_user

logger = logging.getLogger(__name__)

ENV_FIELD_MAP = {
    'api_key': 'env_api_key',
    'api_secret': 'env_api_secret',
    'api_url': 'env_api_url',
    'client_id': 'env_client_id',
    'client_secret': 'env_client_secret',
}
SECRET_ENV_FIELDS = ('api_key', 'api_secret', 'client_id', 'client_secret')
EDITABLE_FIELDS = (
    'name', 'provider', 'api_key', 'api_secret', 'api_url', 'client_id',
    'client_secret', 'environment', 'is_active', 'description',
    'env_api_key', 'env_api_secret', 'env_api_url', 'env_client_id',
    'env_client_secret', 'env_sync_enabled',
)
AUDIT_ALLOWED_KEYS = {
    'fields', 'status', 'environment', 'provider', 'name', 'variables',
    'removed', 'result', 'reason', 'error', 'field', 'integration',
}
ENV_NAME_PATTERN = re.compile(r'^[A-Z][A-Z0-9_]*$')
TIMEOUT_SECONDS = 8


class EnvSyncError(Exception):
    """Raised by internal helpers when a .env write cannot be completed."""


class SecretAccessDenied(Exception):
    """Raised when an administrator lacks the reveal permission."""


# ── Authorization ─────────────────────────────────────────────────────────

def is_api_key_admin(user) -> bool:
    """Global staff only; store-scoped accounts are handled by middleware too."""
    if not user or not user.is_authenticated or not user.is_staff:
        return False
    return bool(user.is_superuser or not is_store_scoped_user(user))


def can_reveal_secrets(user) -> bool:
    """Copy / show requires superuser status or the explicit model permission."""
    if not is_api_key_admin(user):
        return False
    return bool(
        user.is_superuser
        or user.has_perm('store.reveal_apikeyconfig')
    )


# ── Audit ─────────────────────────────────────────────────────────────────

def _client_ip(request):
    if not request:
        return None
    meta = getattr(request, 'META', {})
    forwarded = (meta.get('HTTP_X_FORWARDED_FOR') or '').split(',')
    candidate = forwarded[0].strip() if forwarded else meta.get('REMOTE_ADDR')
    return candidate or None


def _safe_details(details):
    """Keep only field *names* and short, non-secret metadata."""
    safe = {}
    for key, value in (details or {}).items():
        if key not in AUDIT_ALLOWED_KEYS or value is None:
            continue
        text = str(value)
        if len(text) > 250:
            text = text[:247] + '...'
        safe[key] = text
    return safe


def sanitize_message(message, config=None, limit=300) -> str:
    """Remove every configured secret before a message is shown or stored."""
    text = ' '.join(str(message or '').split())
    if config:
        for field in SECRET_FIELDS:
            value = getattr(config, field, '')
            if value:
                text = text.replace(str(value), '***')
    return text[:limit]


def audit(request, action, config=None, config_name='', details=None):
    """Write a safe audit record. Never pass secret values in ``details``."""
    try:
        APIKeyAuditLog.objects.create(
            config=config,
            config_name=config_name or (config.name if config else ''),
            action=action,
            changed_by=request.user if getattr(request, 'user', None) and request.user.is_authenticated else None,
            details=_safe_details(details),
            ip_address=_client_ip(request),
            user_agent=((getattr(request, 'META', {}) or {}).get('HTTP_USER_AGENT') or '')[:500],
        )
    except Exception:
        # Auditing must never break the admin action, but must be visible.
        logger.error('Failed to write API key audit log for action %s', action, exc_info=True)


# ── Serialization ─────────────────────────────────────────────────────────

def serialize_config(config, request=None) -> dict:
    """Public representation: masked secrets only, never raw credentials."""
    data = {
        'id': config.id,
        'name': config.name,
        'provider': config.provider,
        'provider_display': config.get_provider_display(),
        'api_url': config.api_url,
        'environment': config.environment,
        'environment_display': config.get_environment_display(),
        'is_active': config.is_active,
        'description': config.description,
        'created_at': config.created_at.isoformat() if config.created_at else None,
        'updated_at': config.updated_at.isoformat() if config.updated_at else None,
        'env_sync_enabled': config.env_sync_enabled,
        'env_synced_at': config.env_synced_at.isoformat() if config.env_synced_at else None,
        'last_tested_at': config.last_tested_at.isoformat() if config.last_tested_at else None,
        'last_test_status': config.last_test_status,
        'last_test_message': config.last_test_message,
        'created_by': config.created_by.get_full_name() or config.created_by.username if config.created_by else '',
        'updated_by': config.updated_by.get_full_name() or config.updated_by.username if config.updated_by else '',
        'env_mapping': {field: getattr(config, env_field) for field, env_field in ENV_FIELD_MAP.items()},
        'secrets': {
            field: {
                'masked': mask_secret(getattr(config, field)),
                'configured': bool(getattr(config, field)),
            }
            for field in SECRET_FIELDS
        },
        'can_reveal': can_reveal_secrets(request.user) if request else False,
    }
    return data


def serialize_audit(log) -> dict:
    return {
        'action': log.get_action_display(),
        'user': (log.changed_by.get_full_name() or log.changed_by.username) if log.changed_by else 'System',
        'created_at': log.created_at.isoformat(),
        'ip_address': str(log.ip_address or ''),
        'details': log.details or {},
    }


# ── Validation ────────────────────────────────────────────────────────────

def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def validate_payload(payload, partial=False, instance=None) -> tuple:
    """Return ``(cleaned, errors)``. ``cleaned`` contains only supplied keys."""
    payload = payload or {}
    cleaned = {}
    errors = {}
    allowed = set(EDITABLE_FIELDS)

    def supplied(field):
        return field in payload

    if not partial or supplied('name'):
        name = str(payload.get('name') or '').strip()
        if not name:
            errors['name'] = 'API Name is required.'
        elif len(name) > 100:
            errors['name'] = 'API Name must be 100 characters or fewer.'
        else:
            duplicate = APIKeyConfig.objects.filter(name__iexact=name)
            if instance:
                duplicate = duplicate.exclude(pk=instance.pk)
            if duplicate.exists():
                errors['name'] = 'An API configuration with this name already exists.'
            else:
                cleaned['name'] = name

    if not partial or supplied('provider'):
        provider = str(payload.get('provider') or '').strip()
        valid = {choice for choice, _ in PROVIDER_CHOICES}
        if provider not in valid:
            errors['provider'] = 'Select a valid API provider.'
        else:
            cleaned['provider'] = provider

    if not partial or supplied('environment'):
        environment = str(payload.get('environment') or 'development').strip()
        valid = {choice for choice, _ in ENVIRONMENT_CHOICES}
        if environment not in valid:
            errors['environment'] = 'Environment must be Development or Production.'
        else:
            cleaned['environment'] = environment

    if supplied('is_active') or not partial:
        cleaned['is_active'] = _as_bool(payload.get('is_active'), default=True)

    if supplied('env_sync_enabled'):
        cleaned['env_sync_enabled'] = _as_bool(payload.get('env_sync_enabled'), default=True)

    for field in ('api_key', 'api_secret', 'client_id', 'client_secret', 'api_url', 'description'):
        if supplied(field):
            value = str(payload.get(field) or '').strip()
            max_len = 500 if field == 'api_url' else (2000 if field == 'description' else 4000)
            if len(value) > max_len:
                errors[field] = f'Must be {max_len} characters or fewer.'
            else:
                cleaned[field] = value

    # Endpoint validation (SMTP accepts host:port rather than a URL).
    if 'api_url' in cleaned and cleaned['api_url']:
        provider = cleaned.get('provider') or (instance.provider if instance else 'custom')
        url = cleaned['api_url']
        if provider == 'smtp':
            if not re.match(r'^[A-Za-z0-9.-]+(?::\d{1,5})?$', url):
                errors['api_url'] = 'Enter an SMTP host, optionally with :port.'
        else:
            try:
                URLValidator(schemes=['http', 'https'])(url)
            except DjangoValidationError:
                errors['api_url'] = 'Enter a valid http(s) endpoint URL.'

    for field in ENV_FIELD_MAP.values():
        if supplied(field):
            value = str(payload.get(field) or '').strip()
            if value and not ENV_NAME_PATTERN.match(value):
                errors[field] = 'Use an uppercase variable name (letters, digits, underscore).'
            else:
                cleaned[field] = value

    for key in payload:
        if key not in allowed and key not in ('env_sync_enabled',):
            errors[key] = 'Unknown field.'

    return cleaned, errors


def _apply_env_defaults(cleaned: dict, provider: str) -> None:
    defaults = PROVIDER_ENV_DEFAULTS.get(provider, {})
    for field, env_field in ENV_FIELD_MAP.items():
        if not cleaned.get(env_field) and defaults.get(field):
            cleaned[env_field] = defaults[field]


# ── CRUD ──────────────────────────────────────────────────────────────────

def import_env_configs(request=None) -> dict:
    """Idempotently create encrypted configs for integrations already in .env.

    Only known provider mappings are inspected, no values are returned, and
    existing configurations are never modified. Safe to call on every page
    load or from the management command.
    """
    values = env_manager.read_env_variables()
    labels = dict(PROVIDER_CHOICES)
    created = []
    skipped = []

    for provider, defaults in PROVIDER_ENV_DEFAULTS.items():
        name = f'{labels.get(provider, provider)} Integration'
        if APIKeyConfig.objects.filter(name__iexact=name).exists():
            skipped.append(name)
            continue

        field_values = {
            field: values.get(env_name, '') if env_name else ''
            for field, env_name in defaults.items()
        }
        if not any(field_values.get(field) for field in SECRET_FIELDS):
            skipped.append(name)
            continue

        config = APIKeyConfig(name=name, provider=provider, env_sync_enabled=True)
        for field, value in field_values.items():
            if hasattr(config, field):
                setattr(config, field, value)
        for field, env_name in defaults.items():
            if env_name:
                setattr(config, f'env_{field}', env_name)
        if request:
            config.created_by = request.user
            config.updated_by = request.user
        config.save()
        audit(request, 'env_imported', config, details={
            'variables': ', '.join(sorted(name for name in defaults.values() if name)),
        })
        created.append(name)

    return {'created': created, 'skipped': skipped}


def _sync_env(config, request) -> str:
    """Sync mapped credentials to .env. Returns a user-facing warning or ''."""
    mapping = config.env_mapping()
    if not mapping:
        return ''
    try:
        result = env_manager.update_env_variables(mapping)
        env_manager.apply_runtime_config(mapping)
        APIKeyConfig.objects.filter(pk=config.pk).update(env_synced_at=timezone.now())
        config.env_synced_at = timezone.now()
        audit(request, 'env_synced', config, details={'variables': ', '.join(sorted(mapping))})
        if result.get('appended'):
            return 'New environment variables were appended to .env.'
        return ''
    except Exception as exc:
        logger.error('Environment sync failed for API key %s: %s', config.name, type(exc).__name__)
        audit(request, 'env_failed', config, details={'error': type(exc).__name__})
        return 'Configuration saved, but the .env update failed. Check server permissions.'


@transaction.atomic
def create_config(request, payload) -> tuple:
    cleaned, errors = validate_payload(payload, partial=False)
    if errors:
        return None, errors
    _apply_env_defaults(cleaned, cleaned['provider'])
    config = APIKeyConfig(**cleaned)
    config.created_by = request.user
    config.updated_by = request.user
    config.save()
    audit(request, 'created', config, details={
        'name': config.name, 'provider': config.provider,
        'environment': config.environment,
        'fields': ', '.join(sorted(k for k in cleaned if k in EDITABLE_FIELDS)),
    })
    warning = _sync_env(config, request)
    return config, {'warning': warning}


@transaction.atomic
def update_config(request, config, payload) -> tuple:
    cleaned, errors = validate_payload(payload, partial=True, instance=config)
    if errors:
        return None, errors

    changed = []
    secret_changed = []
    for field, value in cleaned.items():
        # Blank secret inputs mean "keep the existing credential".
        if field in SECRET_FIELDS and value == '':
            continue
        if getattr(config, field) != value:
            setattr(config, field, value)
            changed.append(field)
            if field in SECRET_FIELDS:
                secret_changed.append(field)

    config.updated_by = request.user
    config.save()
    audit(request, 'secret_updated' if secret_changed else 'updated', config, details={
        'fields': ', '.join(sorted(changed)),
        'environment': config.environment if 'environment' in changed else '',
    })
    warning = ''
    if any(field in changed for field in ENV_FIELD_MAP) or any(
        field in changed for field in ENV_FIELD_MAP.values()
    ) or 'env_sync_enabled' in changed:
        warning = _sync_env(config, request)
    return config, {'warning': warning}


@transaction.atomic
def set_status(request, config, is_active: bool) -> APIKeyConfig:
    previous = config.is_active
    config.is_active = bool(is_active)
    config.updated_by = request.user
    config.save(update_fields=['is_active', 'updated_at', 'updated_by'])
    audit(
        request, 'activated' if config.is_active else 'deactivated', config,
        details={'status': 'active' if config.is_active else 'inactive'},
    )
    return config


@transaction.atomic
def delete_config(request, config, purge_env=False) -> dict:
    name = config.name
    mapping = config.env_mapping() if purge_env else {}
    config_id = config.pk
    config.delete()
    audit(request, 'deleted', None, config_name=name, details={'name': name})
    result = {'id': config_id, 'name': name, 'env_removed': []}
    if mapping:
        try:
            removed = env_manager.delete_env_variables(mapping.keys())
            env_manager.apply_runtime_config({key: '' for key in mapping})
            audit(request, 'env_synced', None, config_name=name,
                  details={'removed': ', '.join(removed.get('removed', []))})
            result['env_removed'] = removed.get('removed', [])
        except Exception as exc:
            logger.error('Failed to remove env variables for %s: %s', name, type(exc).__name__)
            audit(request, 'env_failed', None, config_name=name, details={'error': type(exc).__name__})
            result['warning'] = 'Configuration deleted, but .env cleanup failed.'
    return result


def reveal_secret(request, config, field, action='revealed') -> str:
    """Return a raw secret only to authorized admins, and log the access."""
    if not can_reveal_secrets(request.user):
        raise SecretAccessDenied('You are not authorized to reveal API credentials.')
    if field not in SECRET_FIELDS:
        raise ValueError('Unknown credential field.')
    audit(request, action, config, details={'field': field})
    return getattr(config, field)


# ── Connection testing ────────────────────────────────────────────────────

def _response_message(response, config) -> str:
    payload = {}
    try:
        payload = response.json()
    except (ValueError, TypeError):
        pass
    if isinstance(payload, dict):
        for key in ('message', 'error', 'error_description', 'description'):
            if payload.get(key):
                return sanitize_message(payload[key], config)
    return sanitize_message(response.text, config) or f'HTTP {response.status_code}'


def _values(config) -> dict:
    return {field: getattr(config, field, '') for field in SECRET_FIELDS}


def _test_cashfree(config, values) -> tuple:
    base = normalize_api_base_url(
        config.api_url or PROVIDER_DEFAULT_URLS['cashfree'],
        config.environment,
    )
    endpoint = env_manager.validate_target_url(base, config.environment)
    return verify_credentials(
        app_id=values['api_key'] or values['client_id'],
        secret=values['api_secret'],
        base_url=endpoint,
        environment=config.environment,
        api_version=getattr(settings, 'CASHFREE_API_VERSION', '2023-08-01'),
        timeout=TIMEOUT_SECONDS,
    )


def _test_shiprocket(config, values) -> tuple:
    base = (config.api_url or PROVIDER_DEFAULT_URLS['shiprocket']).rstrip('/')
    target = base + '/auth/login'
    url = env_manager.validate_target_url(target, config.environment)
    if values['api_key'] and values['api_secret']:
        response = requests.post(
            url,
            json={'email': values['api_key'], 'password': values['api_secret']},
            timeout=TIMEOUT_SECONDS,
        )
        try:
            token = (response.json() or {}).get('token')
        except (ValueError, AttributeError):
            token = None
        success = response.status_code == 200 and bool(token)
        if success:
            return True, 'Credentials accepted; login token received.', response.status_code
        if response.status_code in (401, 403):
            return False, 'Authentication failed — check email and password.', response.status_code
        return False, _response_message(response, config), response.status_code

    token = values['client_secret'] or values['api_key']
    if not token:
        return False, 'No Shiprocket token or email/password is configured.', None
    orders_url = env_manager.validate_target_url(base + '/orders?per_page=1', config.environment)
    response = requests.get(orders_url, headers={'Authorization': f'Bearer {token}'}, timeout=TIMEOUT_SECONDS)
    success = response.status_code < 400
    return success, ('Token accepted; API responded successfully.' if success
                     else _response_message(response, config)), response.status_code


def _test_twilio(config, values) -> tuple:
    sid = values['client_id'] or values['api_key']
    token = values['api_secret'] or values['client_secret']
    if not sid or not token:
        return False, 'Account SID and auth token are both required.', None
    base = (config.api_url or PROVIDER_DEFAULT_URLS['twilio']).rstrip('/')
    url = env_manager.validate_target_url(f'{base}/Accounts/{quote(sid, safe="")}.json', config.environment)
    response = requests.get(url, auth=(sid, token), timeout=TIMEOUT_SECONDS)
    success = response.status_code == 200
    if success:
        return True, 'Credentials accepted; account lookup succeeded.', response.status_code
    if response.status_code in (401, 403):
        return False, 'Authentication failed — check SID and auth token.', response.status_code
    return False, _response_message(response, config), response.status_code


def _test_groq(config, values) -> tuple:
    base = (config.api_url or PROVIDER_DEFAULT_URLS['groq']).rstrip('/')
    url = env_manager.validate_target_url(base + '/models', config.environment)
    response = requests.get(
        url,
        headers={'Authorization': f"Bearer {values['api_key']}", 'Accept': 'application/json'},
        timeout=TIMEOUT_SECONDS,
    )
    success = response.status_code < 400
    if success:
        return True, 'Credentials accepted; models endpoint responded.', response.status_code
    if response.status_code in (401, 403):
        return False, 'Authentication failed — check the API key.', response.status_code
    return False, _response_message(response, config), response.status_code


def _test_smtp(config, values) -> tuple:
    target = config.api_url or 'smtp.gmail.com:587'
    if ':' in target:
        host, port_text = target.rsplit(':', 1)
        port = int(port_text)
    else:
        host, port = target, 587
    if not re.match(r'^[A-Za-z0-9.-]+$', host):
        return False, 'Invalid SMTP host.', None
    if not values['api_key'] or not values['api_secret']:
        return False, 'SMTP username and password are both required.', None
    server = None
    try:
        server = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
        server.starttls()
        server.login(values['api_key'], values['api_secret'])
        return True, 'SMTP login succeeded.', None
    except smtplib.SMTPAuthenticationError:
        return False, 'SMTP authentication failed — check username and password.', None
    except (smtplib.SMTPException, OSError):
        return False, 'Could not connect to the SMTP server.', None
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def _test_custom(config, values) -> tuple:
    if not config.api_url:
        return False, 'An API URL / endpoint is required for a connection test.', None
    url = env_manager.validate_target_url(config.api_url, config.environment)
    headers = {'Accept': 'application/json'}
    if values['api_key']:
        headers['Authorization'] = f"Bearer {values['api_key']}"
    if values['client_id']:
        headers['X-Client-Id'] = values['client_id']
    if values['client_secret']:
        headers['X-Client-Secret'] = values['client_secret']
    response = requests.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
    success = response.status_code < 400
    if success:
        return True, 'Endpoint responded successfully.', response.status_code
    if response.status_code in (401, 403):
        return False, 'Authentication failed — check the configured credentials.', response.status_code
    return False, _response_message(response, config), response.status_code


def test_connection(config) -> dict:
    """Run a server-side connectivity check; returns sanitized results only."""
    values = _values(config)
    strategies = {
        'cashfree': _test_cashfree,
        'shiprocket': _test_shiprocket,
        'twilio': _test_twilio,
        'groq': _test_groq,
        'smtp': _test_smtp,
        'custom': _test_custom,
    }
    strategy = strategies.get(config.provider, _test_custom)
    checked_at = timezone.now()
    try:
        success, message, http_status = strategy(config, values)
    except (requests.RequestException, ValueError) as exc:
        success, http_status = False, None
        message = f'Connection failed: {sanitize_message(exc, config, 160)}'
    except Exception as exc:
        # Never expose tracebacks or unexpected response bodies.
        logger.error('API connection test error for %s: %s', config.name, type(exc).__name__)
        success, http_status = False, None
        message = f'Connection failed: unexpected {type(exc).__name__}.'

    message = sanitize_message(message, config)
    APIKeyConfig.objects.filter(pk=config.pk).update(
        last_tested_at=checked_at,
        last_test_status='success' if success else 'failed',
        last_test_message=message,
    )
    return {
        'success': success,
        'message': message,
        'http_status': http_status,
        'provider': config.provider,
        'checked_at': checked_at.isoformat(),
    }
