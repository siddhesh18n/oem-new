import logging
from django.apps import AppConfig
from django.conf import settings

logger = logging.getLogger(__name__)


class StoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'store'

    def ready(self):
        import store.signals
        self._check_shiprocket_config()

    def _check_shiprocket_config(self):
        api_token = getattr(settings, 'SHIPROCKET_API_TOKEN', '')
        email = getattr(settings, 'SHIPROCKET_EMAIL', '')
        password = getattr(settings, 'SHIPROCKET_PASSWORD', '')

        if api_token:
            logger.info('Shiprocket: configured via SHIPROCKET_API_TOKEN')
        elif email and password:
            logger.info(
                'Shiprocket: configured via SHIPROCKET_EMAIL=%s',
                email
            )
        else:
            logger.warning(
                'Shiprocket is NOT configured. Set SHIPROCKET_EMAIL and '
                'SHIPROCKET_PASSWORD (or SHIPROCKET_API_TOKEN) in .env '
                'for automated shipment creation.'
            )