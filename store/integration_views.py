"""Server-rendered admin pages for Integrations Management."""

import json

from django.conf import settings
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, render

from .admin_dashboard_views import _admin_context
from .api_key_services import is_api_key_admin
from .integration_catalog import CATEGORIES
from .integration_models import CATEGORY_CHOICES, Integration
from .integration_services import (
    import_env_configs, is_integration_admin, seed_catalog, serialize_integration,
    serialize_log,
)


@login_required
@user_passes_test(is_api_key_admin)
def general_settings(request):
    """Lightweight general settings hub; no credentials are read or displayed."""
    return render(request, 'store/admin_dashboard/general_settings.html', {
        'site_name': 'OWNEATMART',
        'timezone': getattr(settings, 'TIME_ZONE', 'UTC'),
        'debug_mode': bool(getattr(settings, 'DEBUG', False)),
        **_admin_context('settings', 'general'),
    })


@login_required
@user_passes_test(is_integration_admin)
def integrations_list(request):
    created = seed_catalog(request)
    if created:
        # First run: make credentials already present in .env visible immediately.
        import_env_configs(request)

    integrations = Integration.objects.prefetch_related('configurations', 'connection_logs').all()
    serialized = [serialize_integration(item, request) for item in integrations]
    by_slug = {item['slug']: item for item in serialized}
    meta = {item['slug']: item for item in CATEGORIES}
    categories = []
    for slug, label in CATEGORY_CHOICES:
        items = [by_slug[item.slug] for item in integrations if item.category == slug]
        if items:
            categories.append({**meta.get(slug, {}), 'name': label, 'integrations': items})

    return render(request, 'store/admin_dashboard/integrations.html', {
        'categories': categories,
        'total_count': len(serialized),
        'integrations_data': json.dumps(serialized),
        'can_reveal': request.user.is_superuser or request.user.has_perm('store.reveal_integrationconfig')
        or request.user.has_perm('store.reveal_apikeyconfig'),
        'category_choices': CATEGORY_CHOICES,
        **_admin_context('settings', 'integrations'),
    })


@login_required
@user_passes_test(is_integration_admin)
def integration_detail(request, slug):
    integration = get_object_or_404(
        Integration.objects.prefetch_related('configurations', 'connection_logs'), slug=slug
    )
    data = serialize_integration(integration, request)
    logs = integration.connection_logs.select_related('tested_by')[:20]
    return render(request, 'store/admin_dashboard/integration_detail.html', {
        'integration': integration,
        'integration_data': json.dumps(data),
        'fields': data['fields'],
        'connection': data['connection'],
        'logs': [serialize_log(log) for log in logs],
        'can_reveal': data['can_reveal'],
        **_admin_context('settings', 'integrations'),
    })
