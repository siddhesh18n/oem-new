"""Server-rendered admin pages for API Key Management."""

import json

from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, render

from .api_key_models import APIKeyAuditLog, APIKeyConfig, PROVIDER_CHOICES
from .api_key_services import (
    import_env_configs, is_api_key_admin, serialize_audit, serialize_config,
)
from .services.credential_crypto import mask_secret
from .admin_dashboard_views import _admin_context


@login_required
@user_passes_test(is_api_key_admin)
def api_key_list(request):
    # First-run bootstrap: surface integrations that already exist in .env.
    # Skipped once an import has happened before or a configuration was deleted,
    # so a deliberate empty list is never silently repopulated.
    if (not APIKeyConfig.objects.exists()
            and not APIKeyAuditLog.objects.filter(action__in=['env_imported', 'deleted']).exists()):
        import_env_configs(request)

    configs = APIKeyConfig.objects.select_related('created_by', 'updated_by').all()
    return render(request, 'store/admin_dashboard/api_keys.html', {
        'configs': configs,
        # Masked representation for the edit drawer — never contains secrets.
        'configs_data': json.dumps([serialize_config(config, request) for config in configs]),
        'providers': PROVIDER_CHOICES,
        'can_reveal': is_api_key_admin(request.user) and (
            request.user.is_superuser or request.user.has_perm('store.reveal_apikeyconfig')
        ),
        **_admin_context('settings', 'api_keys'),
    })


@login_required
@user_passes_test(is_api_key_admin)
def api_key_detail(request, config_id):
    config = get_object_or_404(
        APIKeyConfig.objects.select_related('created_by', 'updated_by'), pk=config_id
    )
    logs = config.audit_logs.select_related('changed_by')[:30]
    return render(request, 'store/admin_dashboard/api_key_detail.html', {
        'config': config,
        'config_data': json.dumps(serialize_config(config, request)),
        'secret_rows': [
            {
                'field': field,
                'label': label,
                'masked': mask_secret(getattr(config, field)),
            }
            for field, label in (
                ('api_key', 'API Key'),
                ('api_secret', 'API Secret'),
                ('client_id', 'Client ID'),
                ('client_secret', 'Client Secret'),
            )
        ],
        'audit_logs': [serialize_audit(log) for log in logs],
        'providers': PROVIDER_CHOICES,
        'can_reveal': request.user.is_superuser or request.user.has_perm('store.reveal_apikeyconfig'),
        **_admin_context('settings', 'api_keys'),
    })
