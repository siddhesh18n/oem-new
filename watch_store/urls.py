from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from store import integration_views

urlpatterns = [
    # Admin-friendly aliases for the integration pages described in the spec.
    path('admin/settings/integrations/', integration_views.integrations_list,
         name='integrations_admin_alias'),
    path('admin/settings/integrations/<slug:slug>/', integration_views.integration_detail,
         name='integrations_admin_detail_alias'),
    path('admin/', admin.site.urls),
    path('', include('store.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)