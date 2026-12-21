from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone

import store.services.credential_crypto


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0044_api_key_management'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Integration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=120)),
                ('slug', models.SlugField(max_length=140, unique=True)),
                ('category', models.CharField(choices=[('sales', 'Sales Channels'), ('erp', 'ERP & Inventory'), ('courier', 'Couriers & Shipping'), ('payment', 'Payments'), ('sms', 'SMS & Communication'), ('custom', 'Custom')], default='custom', max_length=30)),
                ('provider', models.CharField(blank=True, default='', max_length=120)),
                ('logo', models.CharField(blank=True, default='', max_length=500)),
                ('logo_text', models.CharField(blank=True, default='', max_length=6)),
                ('logo_icon', models.CharField(blank=True, default='fas fa-plug', max_length=80)),
                ('logo_color', models.CharField(blank=True, default='#2563eb', max_length=30)),
                ('description', models.TextField(blank=True, default='')),
                ('status', models.CharField(choices=[('active', 'Active'), ('inactive', 'Inactive')], default='active', max_length=20)),
                ('environment', models.CharField(choices=[('development', 'Testing / Development'), ('production', 'Production')], default='development', max_length=20)),
                ('api_endpoint', models.CharField(blank=True, default='', max_length=500)),
                ('fields_config', models.JSONField(blank=True, default=list)),
                ('is_custom', models.BooleanField(default=False)),
                ('sort_order', models.PositiveIntegerField(default=100)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='integrations_created', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Integration',
                'verbose_name_plural': 'Integrations',
                'ordering': ['sort_order', 'name'],
                'permissions': [('reveal_integrationconfig', 'Can reveal integration credentials')],
            },
        ),
        migrations.CreateModel(
            name='IntegrationConfiguration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('configuration_key', models.CharField(max_length=120)),
                ('encrypted_value', store.services.credential_crypto.EncryptedTextField(blank=True, default='')),
                ('environment', models.CharField(choices=[('development', 'Testing / Development'), ('production', 'Production')], default='development', max_length=20)),
                ('env_variable', models.CharField(blank=True, default='', max_length=120)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('integration', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='configurations', to='store.integration')),
            ],
            options={
                'verbose_name': 'Integration Configuration',
                'verbose_name_plural': 'Integration Configurations',
                'ordering': ['configuration_key'],
            },
        ),
        migrations.AddConstraint(
            model_name='integrationconfiguration',
            constraint=models.UniqueConstraint(fields=('integration', 'configuration_key', 'environment'), name='uniq_integration_config_key_environment'),
        ),
        migrations.CreateModel(
            name='IntegrationConnectionLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('connection_status', models.CharField(choices=[('success', 'Connection Successful'), ('auth_failed', 'Authentication Failed'), ('invalid_key', 'Invalid API Key'), ('server_error', 'API Server Not Responding'), ('missing_config', 'Configuration Missing'), ('failed', 'Connection Failed')], default='failed', max_length=30)),
                ('response_message', models.TextField(blank=True, default='')),
                ('http_status', models.PositiveIntegerField(blank=True, null=True)),
                ('tested_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('integration', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='connection_logs', to='store.integration')),
                ('tested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='integration_tests', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Integration Connection Log',
                'verbose_name_plural': 'Integration Connection Logs',
                'ordering': ['-tested_at'],
                'indexes': [models.Index(fields=['integration', '-tested_at'], name='store_integ_integra_ae6c97_idx'), models.Index(fields=['-tested_at'], name='store_integ_tested__76a881_idx')],
            },
        ),
    ]
