from django.http import HttpResponseForbidden
from django.urls import Resolver404, resolve

from .store_access import is_store_scoped_user


class StoreDashboardAccessMiddleware:
    allowed_url_names = {
        'login',
        'logout',
        'rbac_select_store',
        'rbac_orders',
        'rbac_orders_status',
        'rbac_order_detail',
        'rbac_order_status',
        'rbac_order_create_shipment',
        'rbac_order_retry_shipment',
        'rbac_order_sync_tracking',
        'rbac_reports',
        'rbac_products',
        'rbac_sales_export',
        'rbac_stock_export',
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and not user.is_superuser and is_store_scoped_user(user):
            if request.path_info.startswith(('/static/', '/media/')):
                return self.get_response(request)
            try:
                match = resolve(request.path_info)
            except Resolver404:
                match = None
            if not match or match.url_name not in self.allowed_url_names:
                return HttpResponseForbidden(
                    'Store accounts may access only their authorized dashboard pages.'
                )
        return self.get_response(request)
