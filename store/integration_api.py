"""DRF endpoints for Integrations Management.

Mounted at ``/api/admin/integrations/``. All endpoints require an authenticated
global administrator and use Django session authentication so unsafe methods are
protected by CSRF. Sensitive test/reveal actions have their own rate limit.
"""

from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from .integration_models import Integration
from .integration_services import (
    IntegrationError, can_reveal_secrets, create_integration, delete_credentials,
    delete_integration, detect_env_configs, import_env_configs, is_integration_admin,
    save_credentials, seed_catalog, serialize_integration, serialize_log, set_status,
    test_connection, update_integration, reveal_credential,
)


class IntegrationSensitiveThrottle(ScopedRateThrottle):
    scope = 'integration_sensitive'


def _guard(request):
    if not is_integration_admin(request.user):
        return Response(
            {'detail': 'Administrator access is required to manage integrations.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _payload(request):
    data = request.data
    return dict(data) if hasattr(data, 'items') else {}


def _get_integration(pk):
    return Integration.objects.filter(pk=pk).first()


@api_view(['GET', 'POST'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integrations(request):
    denied = _guard(request)
    if denied:
        return denied

    if request.method == 'GET':
        if not Integration.objects.exists():
            seed_catalog(request)
        integrations = Integration.objects.prefetch_related('configurations', 'connection_logs').all()
        return Response({
            'results': [serialize_integration(item, request) for item in integrations],
            'can_reveal': can_reveal_secrets(request.user),
        })

    integration, errors = create_integration(request, _payload(request))
    if integration is None:
        return Response(
            {'message': 'Please correct the highlighted fields.', 'errors': errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({
        'message': f'Integration "{integration.name}" was added.',
        'integration': serialize_integration(integration, request),
    }, status=status.HTTP_201_CREATED)


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integration_detail(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response({'integration': serialize_integration(integration, request)})

    if request.method == 'DELETE':
        result = delete_integration(request, integration)
        return Response({'message': f'Integration "{result["name"]}" was deleted.'})

    integration, errors = update_integration(request, integration, _payload(request))
    if integration is None:
        return Response(
            {'message': 'Please correct the highlighted fields.', 'errors': errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({
        'message': f'Integration "{integration.name}" was updated.',
        'integration': serialize_integration(integration, request),
    })


@api_view(['GET', 'POST', 'PUT', 'DELETE'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integration_credentials(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        data = serialize_integration(integration, request)
        return Response({
            'fields': data['fields'],
            'can_reveal': data['can_reveal'],
        })

    if request.method == 'DELETE':
        result, errors = delete_credentials(request, integration, _payload(request))
        if result is None:
            return Response(
                {'message': 'Please correct the highlighted fields.', 'errors': errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({
            'message': f'Credentials removed for {len(result["fields"])} field(s).',
            **result,
            'fields_data': serialize_integration(integration, request)['fields'],
        })

    result, errors = save_credentials(request, integration, _payload(request))
    if result is None:
        return Response(
            {'message': 'Please correct the highlighted fields.', 'errors': errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({
        'message': 'Configuration saved successfully.' if result['fields'] else 'No changes to save.',
        'warning': result.get('warning', ''),
        'saved_fields': result['fields'],
        'fields_data': serialize_integration(integration, request)['fields'],
    })


@api_view(['POST'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([IntegrationSensitiveThrottle])
def api_integration_credentials_reveal(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)
    key = str(_payload(request).get('configuration_key') or request.data.get('field') or '')
    purpose = str(_payload(request).get('purpose') or 'revealed')
    try:
        value = reveal_credential(request, integration, key, purpose)
    except IntegrationError as exc:
        code = status.HTTP_403_FORBIDDEN if 'not authorized' in str(exc).lower() else status.HTTP_400_BAD_REQUEST
        return Response({'detail': str(exc)}, status=code)
    return Response({'configuration_key': key, 'value': value})


@api_view(['PATCH', 'POST'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integration_status(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)
    payload = _payload(request)
    if 'status' not in payload and 'is_active' not in payload:
        return Response({'message': 'status is required.'}, status=status.HTTP_400_BAD_REQUEST)
    raw = payload.get('status', payload.get('is_active'))
    value = 'active' if raw is True or (isinstance(raw, str) and raw.lower() in ('1', 'true', 'yes', 'on', 'active')) else 'inactive'
    try:
        integration = set_status(request, integration, value)
    except IntegrationError as exc:
        return Response({'message': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({
        'message': f'Integration is now {integration.get_status_display().lower()}.',
        'integration': serialize_integration(integration, request),
    })


@api_view(['POST'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([IntegrationSensitiveThrottle])
def api_integration_test(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)
    result = test_connection(integration, request)
    return Response({
        'message': result['status_label'],
        'detail_message': result['message'],
        **result,
    })


@api_view(['GET'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integration_logs(request, pk):
    denied = _guard(request)
    if denied:
        return denied
    integration = _get_integration(pk)
    if not integration:
        return Response({'detail': 'Integration not found.'}, status=status.HTTP_404_NOT_FOUND)
    logs = integration.connection_logs.select_related('tested_by')[:50]
    return Response({'results': [serialize_log(log) for log in logs]})


@api_view(['GET'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integrations_env(request):
    denied = _guard(request)
    if denied:
        return denied
    return Response({'integrations': detect_env_configs()})


@api_view(['POST'])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAuthenticated])
def api_integrations_import_env(request):
    denied = _guard(request)
    if denied:
        return denied
    result = import_env_configs(request)
    count = len(result['created'])
    return Response({
        'message': f'Imported {count} integration(s) from .env.' if count else 'No new integrations found in .env.',
        **result,
    })
