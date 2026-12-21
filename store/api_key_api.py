"""DRF endpoints for Admin API Key Management (all under /api/v1/admin/).

Every endpoint requires an authenticated global administrator. Store-scoped
accounts are additionally blocked by ``StoreDashboardAccessMiddleware``.
"""

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .api_key_models import (
    APIKeyAuditLog, APIKeyConfig, PROVIDER_ENV_DEFAULTS, SECRET_FIELDS,
)
from .api_key_services import (
    SecretAccessDenied, audit, can_reveal_secrets, create_config, delete_config,
    import_env_configs, is_api_key_admin, reveal_secret, serialize_audit,
    serialize_config, set_status, test_connection, update_config,
)
from .services import env_manager


def _admin_guard(request):
    if not is_api_key_admin(request.user):
        return Response(
            {'detail': 'Administrator access is required for API key management.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _payload(request):
    data = request.data
    return dict(data) if hasattr(data, 'items') else {}


def _warning_payload(extra):
    return extra.get('warning', '') if isinstance(extra, dict) else ''


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def api_admin_api_keys(request):
    denied = _admin_guard(request)
    if denied:
        return denied

    if request.method == 'GET':
        configs = APIKeyConfig.objects.select_related('created_by', 'updated_by').all()
        return Response({
            'results': [serialize_config(config, request) for config in configs],
            'can_reveal': can_reveal_secrets(request.user),
        })

    config, extra = create_config(request, _payload(request))
    if config is None:
        return Response(
            {'message': 'Please correct the highlighted fields.', 'errors': extra},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({
        'message': f'API key "{config.name}" was created.',
        'warning': _warning_payload(extra),
        'config': serialize_config(config, request),
    }, status=status.HTTP_201_CREATED)


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_detail(request, pk):
    denied = _admin_guard(request)
    if denied:
        return denied
    config = APIKeyConfig.objects.select_related('created_by', 'updated_by').filter(pk=pk).first()
    if not config:
        return Response({'detail': 'API configuration not found.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response({'config': serialize_config(config, request)})

    if request.method == 'DELETE':
        purge = str(request.query_params.get('purge_env', request.data.get('purge_env', ''))).lower() in ('1', 'true', 'yes')
        result = delete_config(request, config, purge_env=purge)
        message = f'API key "{result["name"]}" was deleted.'
        if result.get('env_removed') and purge:
            message += ' Related .env variables were removed.'
        return Response({
            'message': message,
            'warning': result.get('warning', ''),
        }, status=status.HTTP_200_OK)

    config, extra = update_config(request, config, _payload(request))
    if config is None:
        return Response(
            {'message': 'Please correct the highlighted fields.', 'errors': extra},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({
        'message': f'API key "{config.name}" was updated.',
        'warning': _warning_payload(extra),
        'config': serialize_config(config, request),
    })


@api_view(['PATCH', 'POST'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_status(request, pk):
    denied = _admin_guard(request)
    if denied:
        return denied
    config = APIKeyConfig.objects.filter(pk=pk).first()
    if not config:
        return Response({'detail': 'API configuration not found.'}, status=status.HTTP_404_NOT_FOUND)

    if 'is_active' not in request.data:
        return Response({'message': 'is_active is required.'}, status=status.HTTP_400_BAD_REQUEST)

    value = request.data.get('is_active')
    is_active = value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes', 'on')
    config = set_status(request, config, is_active)
    return Response({
        'message': f'API key "{config.name}" is now {"active" if config.is_active else "inactive"}.',
        'config': serialize_config(config, request),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_test(request, pk):
    denied = _admin_guard(request)
    if denied:
        return denied
    config = APIKeyConfig.objects.filter(pk=pk).first()
    if not config:
        return Response({'detail': 'API configuration not found.'}, status=status.HTTP_404_NOT_FOUND)

    result = test_connection(config)
    audit(request, 'tested', config, details={
        'result': 'success' if result['success'] else 'failed',
        'reason': result['message'][:200],
    })
    return Response({
        'message': ('Connection Successful' if result['success'] else 'Connection Failed'),
        'detail_message': result['message'],
        **{key: value for key, value in result.items() if key != 'message'},
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_reveal(request, pk):
    denied = _admin_guard(request)
    if denied:
        return denied
    config = APIKeyConfig.objects.filter(pk=pk).first()
    if not config:
        return Response({'detail': 'API configuration not found.'}, status=status.HTTP_404_NOT_FOUND)

    field = str(request.data.get('field') or '')
    if field not in SECRET_FIELDS:
        return Response({'message': 'Unknown credential field.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        value = reveal_secret(
            request, config, field,
            action='copied' if str(request.data.get('purpose', '')).lower() == 'copy' else 'revealed',
        )
    except SecretAccessDenied as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
    return Response({'field': field, 'value': value})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_audit(request, pk):
    denied = _admin_guard(request)
    if denied:
        return denied
    if not APIKeyConfig.objects.filter(pk=pk).exists():
        return Response({'detail': 'API configuration not found.'}, status=status.HTTP_404_NOT_FOUND)
    logs = APIKeyAuditLog.objects.filter(config_id=pk).select_related('changed_by')[:50]
    return Response({'results': [serialize_audit(log) for log in logs]})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_import_env(request):
    """Import .env credentials into encrypted records (idempotent)."""
    denied = _admin_guard(request)
    if denied:
        return denied
    result = import_env_configs(request)
    count = len(result['created'])
    message = (
        f'Imported {count} integration(s) from .env.'
        if count else 'No new integrations found in .env.'
    )
    return Response({
        'message': message,
        'created': result['created'],
        'skipped': result['skipped'],
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def api_admin_api_key_env(request):
    """Environment variable metadata only — raw values are never returned."""
    denied = _admin_guard(request)
    if denied:
        return denied
    names = set()
    for defaults in PROVIDER_ENV_DEFAULTS.values():
        names.update(name for name in defaults.values() if name)
    for config in APIKeyConfig.objects.all():
        for field in ('env_api_key', 'env_api_secret', 'env_api_url', 'env_client_id', 'env_client_secret'):
            name = getattr(config, field)
            if name:
                names.add(name)
    return Response({'variables': env_manager.env_status(sorted(names))})
