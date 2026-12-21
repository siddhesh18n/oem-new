"""Models for the Admin API Key Management feature.

Kept in a dedicated module and imported from ``store.models`` so Django's app
registry picks them up without touching the large legacy models file.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from .services.credential_crypto import EncryptedTextField, mask_secret

PROVIDER_CHOICES = [
    ('cashfree', 'Cashfree'),
    ('shiprocket', 'Shiprocket'),
    ('twilio', 'Twilio'),
    ('groq', 'Groq AI'),
    ('smtp', 'SMTP / Email'),
    ('custom', 'Custom / Other'),
]

ENVIRONMENT_CHOICES = [
    ('development', 'Development'),
    ('production', 'Production'),
]

SECRET_FIELDS = ('api_key', 'api_secret', 'client_id', 'client_secret')

# Default .env variable names per provider. They are only suggestions; admins
# can override each mapping in the UI.
PROVIDER_ENV_DEFAULTS = {
    'cashfree': {
        'api_key': 'CASHFREE_APP_ID',
        'api_secret': 'CASHFREE_SECRET_KEY',
        'api_url': 'CASHFREE_API_URL',
    },
    'shiprocket': {
        'api_key': 'SHIPROCKET_EMAIL',
        'api_secret': 'SHIPROCKET_PASSWORD',
        'api_url': '',
        'client_secret': 'SHIPROCKET_API_TOKEN',
    },
    'twilio': {
        'api_key': 'TWILIO_ACCOUNT_SID',
        'api_secret': 'TWILIO_AUTH_TOKEN',
        'client_id': 'TWILIO_API_KEY_SID',
        'client_secret': 'TWILIO_API_KEY_SECRET',
    },
    'groq': {
        'api_key': 'GROQ_API_KEY',
        'api_url': '',
    },
    'smtp': {
        'api_key': 'EMAIL_HOST_USER',
        'api_secret': 'EMAIL_HOST_PASSWORD',
    },
    'custom': {},
}

PROVIDER_DEFAULT_URLS = {
    'cashfree': 'https://sandbox.cashfree.com/pg',
    'shiprocket': 'https://apiv2.shiprocket.in/v1/external',
    'twilio': 'https://api.twilio.com/2010-04-01',
    'groq': 'https://api.groq.com/openai/v1',
}

AUDIT_ACTION_CHOICES = [
    ('created', 'Configuration created'),
    ('updated', 'Configuration updated'),
    ('secret_updated', 'Credential updated'),
    ('activated', 'Activated'),
    ('deactivated', 'Deactivated'),
    ('deleted', 'Deleted'),
    ('revealed', 'Credential revealed'),
    ('copied', 'Credential copied'),
    ('tested', 'Connection tested'),
    ('env_synced', 'Environment file updated'),
    ('env_imported', 'Imported from environment file'),
    ('env_failed', 'Environment update failed'),
]


class APIKeyConfig(models.Model):
    """An API integration with encrypted credentials at rest."""

    name = models.CharField(max_length=100, unique=True)
    provider = models.CharField(max_length=40, choices=PROVIDER_CHOICES, default='custom')
    api_key = EncryptedTextField(blank=True, default='')
    api_secret = EncryptedTextField(blank=True, default='')
    # CharField (not URLField) so SMTP providers can store ``host:port``.
    api_url = models.CharField(max_length=500, blank=True, default='')
    client_id = EncryptedTextField(blank=True, default='')
    client_secret = EncryptedTextField(blank=True, default='')
    environment = models.CharField(
        max_length=20, choices=ENVIRONMENT_CHOICES, default='development'
    )
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True, default='')

    # Mapping to legacy .env variables. Values written here are synced by the
    # backend only; the frontend never edits .env directly.
    env_api_key = models.CharField(max_length=120, blank=True, default='')
    env_api_secret = models.CharField(max_length=120, blank=True, default='')
    env_api_url = models.CharField(max_length=120, blank=True, default='')
    env_client_id = models.CharField(max_length=120, blank=True, default='')
    env_client_secret = models.CharField(max_length=120, blank=True, default='')
    env_sync_enabled = models.BooleanField(default=True)
    env_synced_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='api_keys_created'
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='api_keys_updated'
    )

    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True, default='')
    last_test_message = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['name']
        verbose_name = 'API Key Configuration'
        verbose_name_plural = 'API Key Configurations'
        permissions = [
            ('reveal_apikeyconfig', 'Can reveal stored API credentials'),
        ]

    def __str__(self):
        return self.name

    def masked_secrets(self) -> dict:
        return {field: mask_secret(getattr(self, field)) for field in SECRET_FIELDS}

    def env_mapping(self) -> dict:
        """Return ``{env_name: plaintext_value}`` for sync-enabled mappings."""
        pairs = {
            'api_key': self.env_api_key,
            'api_secret': self.env_api_secret,
            'api_url': self.env_api_url,
            'client_id': self.env_client_id,
            'client_secret': self.env_client_secret,
        }
        if not self.env_sync_enabled:
            return {}
        return {name: getattr(self, field) for field, name in pairs.items()
                if name and getattr(self, field)}


class APIKeyAuditLog(models.Model):
    """Append-only record of administrative actions on API configurations."""

    config = models.ForeignKey(
        APIKeyConfig, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='audit_logs'
    )
    config_name = models.CharField(max_length=100, blank=True, default='')
    action = models.CharField(max_length=30, choices=AUDIT_ACTION_CHOICES)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='api_key_audit_logs'
    )
    details = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['config', '-created_at']),
            models.Index(fields=['-created_at']),
        ]

    def __str__(self):
        return f'{self.get_action_display()} — {self.config_name} ({self.created_at:%Y-%m-%d %H:%M})'
