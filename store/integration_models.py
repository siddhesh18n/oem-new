"""Models for the admin Integrations Management module.

These models are registered with the ``store`` app by importing them from
``store.models``. Credentials are stored encrypted at rest with the same Fernet
field used by the API Key Management module.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from .services.credential_crypto import EncryptedTextField, mask_secret

CATEGORY_CHOICES = [
    ('sales', 'Sales Channels'),
    ('erp', 'ERP & Inventory'),
    ('courier', 'Couriers & Shipping'),
    ('payment', 'Payments'),
    ('sms', 'SMS & Communication'),
    ('custom', 'Custom'),
]

INTEGRATION_STATUS_CHOICES = [
    ('active', 'Active'),
    ('inactive', 'Inactive'),
]

ENVIRONMENT_CHOICES = [
    ('development', 'Testing / Development'),
    ('production', 'Production'),
]

CONNECTION_STATUS_CHOICES = [
    ('success', 'Connection Successful'),
    ('auth_failed', 'Authentication Failed'),
    ('invalid_key', 'Invalid API Key'),
    ('server_error', 'API Server Not Responding'),
    ('missing_config', 'Configuration Missing'),
    ('failed', 'Connection Failed'),
]

FIELD_TYPE_CHOICES = [
    ('text', 'Text'),
    ('password', 'Password'),
    ('email', 'Email'),
    ('url', 'URL'),
    ('number', 'Number'),
    ('select', 'Select'),
    ('textarea', 'Text area'),
]


class Integration(models.Model):
    """A configurable third-party integration shown on the admin dashboard."""

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default='custom')
    provider = models.CharField(max_length=120, blank=True, default='')
    logo = models.CharField(max_length=500, blank=True, default='')
    logo_text = models.CharField(max_length=6, blank=True, default='')
    logo_icon = models.CharField(max_length=80, blank=True, default='fas fa-plug')
    logo_color = models.CharField(max_length=30, blank=True, default='#2563eb')
    description = models.TextField(blank=True, default='')
    status = models.CharField(max_length=20, choices=INTEGRATION_STATUS_CHOICES, default='active')
    environment = models.CharField(
        max_length=20, choices=ENVIRONMENT_CHOICES, default='development'
    )
    api_endpoint = models.CharField(max_length=500, blank=True, default='')
    # Field definitions: list of {key, label, type, required, secret, env, choices, help}.
    fields_config = models.JSONField(default=list, blank=True)
    is_custom = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='integrations_created'
    )

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name = 'Integration'
        verbose_name_plural = 'Integrations'
        permissions = [
            ('reveal_integrationconfig', 'Can reveal integration credentials'),
        ]

    def __str__(self):
        return self.name

    @property
    def is_active(self):
        return self.status == 'active'


class IntegrationConfiguration(models.Model):
    """One encrypted configuration value for an integration."""

    integration = models.ForeignKey(
        Integration, on_delete=models.CASCADE, related_name='configurations'
    )
    configuration_key = models.CharField(max_length=120)
    encrypted_value = EncryptedTextField(blank=True, default='')
    environment = models.CharField(
        max_length=20, choices=ENVIRONMENT_CHOICES, default='development'
    )
    env_variable = models.CharField(max_length=120, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['configuration_key']
        constraints = [
            models.UniqueConstraint(
                fields=['integration', 'configuration_key', 'environment'],
                name='uniq_integration_config_key_environment',
            )
        ]
        verbose_name = 'Integration Configuration'
        verbose_name_plural = 'Integration Configurations'

    def __str__(self):
        return f'{self.integration.name}: {self.configuration_key}'

    def masked_value(self) -> str:
        return mask_secret(self.encrypted_value)


class IntegrationConnectionLog(models.Model):
    """Result of a server-side connection verification attempt."""

    integration = models.ForeignKey(
        Integration, on_delete=models.CASCADE, related_name='connection_logs'
    )
    connection_status = models.CharField(
        max_length=30, choices=CONNECTION_STATUS_CHOICES, default='failed'
    )
    response_message = models.TextField(blank=True, default='')
    http_status = models.PositiveIntegerField(null=True, blank=True)
    tested_at = models.DateTimeField(default=timezone.now)
    tested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='integration_tests'
    )

    class Meta:
        ordering = ['-tested_at']
        indexes = [
            models.Index(fields=['integration', '-tested_at']),
            models.Index(fields=['-tested_at']),
        ]
        verbose_name = 'Integration Connection Log'
        verbose_name_plural = 'Integration Connection Logs'

    def __str__(self):
        return f'{self.integration.name}: {self.get_connection_status_display()}'
