"""Cashfree Payment Gateway (PG v2) client.

Both customer checkout and return-shipping payments use Cashfree's current PG
API:

* production: ``https://api.cashfree.com/pg``
* sandbox/testing: ``https://sandbox.cashfree.com/pg``

Credentials are read from Django settings (``CASHFREE_APP_ID`` and
``CASHFREE_SECRET_KEY``) so they can be supplied through ``.env`` or the admin
integration screen.
"""

import logging
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlparse

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_PRODUCTION_URL = 'https://api.cashfree.com/pg'
DEFAULT_SANDBOX_URL = 'https://sandbox.cashfree.com/pg'
PROBE_ORDER_ID = 'cf_connection_check'

PAID_STATUSES = {'PAID'}
FAILED_STATUSES = {
    'FAILED', 'USER_DROPPED', 'CANCELLED', 'CANCELED', 'EXPIRED', 'TERMINATED',
}


class CashfreeError(Exception):
    """Raised when a Cashfree API call cannot be completed."""


def normalize_api_base_url(url='', environment='production'):
    """Return a valid Cashfree PG v2 base URL for the given environment.

    Older installations stored the retired v1 URL
    (``https://test.cashfree.com/api/v1``). Development/testing always uses the
    sandbox, while production always uses the live API unless a custom host was
    explicitly configured.
    """
    raw = str(url or '').strip().rstrip('/')
    production = str(environment or '').strip().lower() == 'production'

    # The v1 API is retired; the equivalent v2 base lives under /pg.
    if '/api/v1' in raw:
        raw = raw.replace('/api/v1', '/pg')

    parsed = urlparse(raw)
    host = (parsed.hostname or '').lower()

    if production:
        if not host or host in ('sandbox.cashfree.com', 'test.cashfree.com'):
            return DEFAULT_PRODUCTION_URL
        if not parsed.path.rstrip('/').endswith('/pg'):
            raw = f'{raw}/pg'
        return raw

    if not host or host == 'api.cashfree.com':
        return DEFAULT_SANDBOX_URL
    if host == 'test.cashfree.com':
        raw = raw.replace('test.cashfree.com', 'sandbox.cashfree.com')
        parsed = urlparse(raw)
    if not parsed.path.rstrip('/').endswith('/pg'):
        raw = f'{raw}/pg'
    return raw


def verify_credentials(*, app_id, secret, base_url='', environment='production',
                       api_version='', timeout=8):
    """Verify Cashfree credentials with a read-only order lookup.

    PG v2 has no list-orders endpoint. A lookup of a non-existent probe order
    returns ``404 order_not_found`` once the credentials authenticate, while a
    bad App ID/Secret returns ``401``/``403``.

    Returns ``(success, message, http_status)``.
    """
    app_id = str(app_id or '').strip()
    secret = str(secret or '').strip()
    if not app_id or not secret:
        return False, 'Cashfree App ID and Secret Key are required.', None

    base = normalize_api_base_url(base_url, environment)
    version = str(
        api_version or getattr(settings, 'CASHFREE_API_VERSION', '')
        or '2023-08-01'
    )

    try:
        response = requests.get(
            f'{base}/orders/{PROBE_ORDER_ID}',
            headers={
                'x-client-id': app_id,
                'x-client-secret': secret,
                'x-api-version': version,
                'Accept': 'application/json',
            },
            timeout=timeout,
        )
    except requests.Timeout:
        return False, 'Cashfree is not responding (timeout).', None
    except requests.RequestException as exc:
        return False, f'Unable to reach Cashfree: {exc}', None

    code = getattr(response, 'status_code', 0)
    body = str(getattr(response, 'text', '') or '')
    lowered = body.lower()

    if 200 <= code < 300:
        return True, 'Cashfree accepted the App ID and Secret Key.', code
    if code in (401, 403):
        return False, f'Cashfree rejected the App ID or Secret Key (HTTP {code}).', code
    if code == 404 and ('order_not_found' in lowered or 'does not exist' in lowered):
        # Authentication succeeded; only the probe order is missing.
        return True, 'Cashfree accepted the App ID and Secret Key.', code
    if code >= 500:
        return False, f'Cashfree server error (HTTP {code}).', code
    if code == 404:
        return False, 'Cashfree API endpoint was not found. Check the API base URL.', code
    return False, f'Cashfree returned an unexpected response (HTTP {code}).', code


def _configured_url():
    return (
        str(getattr(settings, 'CASHFREE_PG_URL', '') or '').strip()
        or str(getattr(settings, 'CASHFREE_API_URL', '') or '').strip()
    )


def api_base_url():
    """Return the PG v2 base URL, upgrading legacy v1 settings if needed."""
    url = _configured_url().rstrip('/')
    if not url:
        return DEFAULT_PRODUCTION_URL
    if 'test.cashfree.com' in url or 'sandbox.cashfree.com' in url:
        return DEFAULT_SANDBOX_URL
    if '/api/v1' in url:
        return DEFAULT_PRODUCTION_URL
    if not url.endswith('/pg'):
        url = url + '/pg'
    return url


def is_sandbox():
    return api_base_url() == DEFAULT_SANDBOX_URL


def checkout_mode():
    """The mode string expected by the Cashfree JavaScript SDK."""
    return 'sandbox' if is_sandbox() else 'production'


def build_callback_url(request, path):
    """Return an HTTPS callback URL that Cashfree will accept.

    Cashfree rejects non-HTTPS ``return_url``/``notify_url`` values with
    ``order_meta.return_url_invalid``. During local development the request is
    usually ``http://127.0.0.1:8000/...``, so we omit the callback instead of
    failing the whole payment.

    Set ``CASHFREE_CALLBACK_BASE_URL`` (for example
    ``https://shop.example.com``) when the app is served behind a proxy and
    Django cannot infer the public HTTPS origin from the request.
    """
    path = str(path or '')
    if not path:
        return ''
    if not path.startswith('/'):
        path = '/' + path

    base = str(
        getattr(settings, 'CASHFREE_CALLBACK_BASE_URL', '') or ''
    ).strip().rstrip('/')
    if base:
        return f'{base}{path}'

    forwarded_proto = str(
        request.META.get('HTTP_X_FORWARDED_PROTO', '') or ''
    ).split(',')[0].strip().lower()
    if forwarded_proto == 'https':
        return request.build_absolute_uri(path).replace('http://', 'https://', 1)

    url = request.build_absolute_uri(path)
    if url.lower().startswith('https://'):
        return url
    return ''


def _credentials():
    app_id = str(getattr(settings, 'CASHFREE_APP_ID', '') or '').strip()
    secret = str(getattr(settings, 'CASHFREE_SECRET_KEY', '') or '').strip()
    if not app_id or not secret:
        raise CashfreeError(
            'Cashfree App ID and Secret Key are not configured.'
        )
    return app_id, secret


def _headers():
    app_id, secret = _credentials()
    return {
        'x-client-id': app_id,
        'x-client-secret': secret,
        'x-api-version': str(
            getattr(settings, 'CASHFREE_API_VERSION', '2023-08-01') or '2023-08-01'
        ),
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }


def _response_message(response, data):
    if isinstance(data, dict):
        for key in ('message', 'error_description', 'error', 'reason'):
            value = data.get(key)
            if value:
                return str(value)
    text = (getattr(response, 'text', '') or '').strip()
    if text:
        return text[:300]
    return f'Cashfree returned HTTP {getattr(response, "status_code", "error")}.'


def create_order(*, order_id, amount, customer_id='', customer_name='',
                 customer_email='', customer_phone='', note='', return_url='',
                 notify_url=''):
    """Create a Cashfree PG v2 order and return the API response.

    The response contains ``payment_session_id`` which is used by the Cashfree
    JavaScript checkout on the client.
    """
    try:
        amount_value = float(
            Decimal(str(amount)).quantize(Decimal('0.01'))
        )
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CashfreeError('Invalid payment amount.') from exc

    payload = {
        'order_id': str(order_id),
        'order_amount': amount_value,
        'order_currency': 'INR',
        'customer_details': {
            'customer_id': str(customer_id or order_id),
            'customer_name': (customer_name or 'Customer')[:100],
            'customer_email': customer_email or 'customer@example.com',
            'customer_phone': customer_phone or '9999999999',
        },
    }
    if note:
        payload['order_note'] = str(note)[:200]

    order_meta = {}
    if return_url:
        order_meta['return_url'] = return_url
    if notify_url:
        order_meta['notify_url'] = notify_url
    if order_meta:
        payload['order_meta'] = order_meta

    try:
        response = requests.post(
            f'{api_base_url()}/orders',
            json=payload,
            headers=_headers(),
            timeout=20,
        )
    except requests.RequestException as exc:
        raise CashfreeError(f'Unable to reach Cashfree: {exc}') from exc

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code not in (200, 201) or not isinstance(data, dict):
        raise CashfreeError(_response_message(response, data))

    if not data.get('payment_session_id'):
        raise CashfreeError(
            _response_message(response, data)
            or 'Cashfree did not return a payment session.'
        )

    return data


def fetch_order(order_id):
    """Fetch a Cashfree order (its status, payment session and reference)."""
    try:
        response = requests.get(
            f'{api_base_url()}/orders/{order_id}',
            headers=_headers(),
            timeout=20,
        )
    except requests.RequestException as exc:
        raise CashfreeError(f'Unable to reach Cashfree: {exc}') from exc

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code != 200 or not isinstance(data, dict):
        raise CashfreeError(_response_message(response, data))

    return data


def order_status(data):
    """Return the upper-case order status from a PG v2 or legacy payload."""
    if not isinstance(data, dict):
        return ''
    status = data.get('order_status') or data.get('orderStatus') or ''
    return str(status).strip().upper()


def normalize_order(data):
    """Add the legacy aliases the rest of the application reads.

    The views store ``orderStatus``/``referenceId`` on orders, so keep those
    keys populated even though the PG v2 API uses snake_case.
    """
    normalized = dict(data or {})
    status = order_status(normalized)
    if status:
        normalized['orderStatus'] = status

    if not normalized.get('referenceId'):
        reference = (
            normalized.get('cf_order_id')
            or normalized.get('payment_session_id')
            or normalized.get('order_id')
        )
        if reference:
            normalized['referenceId'] = str(reference)

    return normalized


REFUND_STATUS_MAP = {
    'SUCCESS': 'completed',
    'COMPLETED': 'completed',
    'PENDING': 'pending',
    'PENDING_APPROVAL': 'pending',
    'ONHOLD': 'pending',
    'PROCESSING': 'processing',
    'FAILED': 'failed',
    'CANCELLED': 'failed',
    'CANCELED': 'failed',
    'REJECTED': 'failed',
}


def normalize_refund_status(value):
    """Map a Cashfree refund status to the status stored on the order."""
    return REFUND_STATUS_MAP.get(str(value or '').strip().upper(), 'processing')


def create_refund(*, order_id, amount, refund_id='', note=''):
    """Create a full or partial refund for a Cashfree PG v2 order.

    ``order_id`` is the Cashfree order id (``order.cashfree_order_id``), not
    our own order number. Raises :class:`CashfreeError` when the refund cannot
    be initiated so the caller can retry or flag it for manual review.
    """
    try:
        amount_value = float(
            Decimal(str(amount)).quantize(Decimal('0.01'))
        )
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CashfreeError('Invalid refund amount.') from exc

    if not str(order_id or '').strip():
        raise CashfreeError('A Cashfree order id is required to create a refund.')
    if amount_value <= 0:
        raise CashfreeError('Refund amount must be greater than zero.')

    payload = {
        'refund_id': str(refund_id or order_id)[:40],
        'refund_amount': amount_value,
    }
    if note:
        payload['refund_note'] = str(note)[:200]

    try:
        response = requests.post(
            f'{api_base_url()}/orders/{order_id}/refunds',
            json=payload,
            headers=_headers(),
            timeout=20,
        )
    except requests.RequestException as exc:
        raise CashfreeError(f'Unable to reach Cashfree: {exc}') from exc

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code not in (200, 201) or not isinstance(data, dict):
        raise CashfreeError(_response_message(response, data))

    return data


def fetch_refund(order_id, refund_reference):
    """Fetch one refund by matching its merchant or Cashfree reference."""
    order_id = str(order_id or '').strip()
    refund_reference = str(refund_reference or '').strip()
    if not order_id or not refund_reference:
        raise CashfreeError('Cashfree order and refund references are required.')

    try:
        response = requests.get(
            f'{api_base_url()}/orders/{quote(order_id, safe="")}/refunds',
            headers=_headers(),
            timeout=20,
        )
    except requests.RequestException as exc:
        raise CashfreeError(f'Unable to reach Cashfree: {exc}') from exc

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code != 200:
        raise CashfreeError(_response_message(response, data))

    refunds = data
    if isinstance(data, dict):
        refunds = data.get('refunds', data.get('data'))
        if isinstance(refunds, dict):
            refunds = refunds.get('refunds', [refunds])
        if refunds is None and (
            data.get('refund_id') or data.get('cf_refund_id')
        ):
            refunds = [data]
    if not isinstance(refunds, list):
        raise CashfreeError('Cashfree returned an invalid refunds response.')

    matches = [
        refund for refund in refunds
        if isinstance(refund, dict)
        and refund_reference in {
            str(refund.get('refund_id') or ''),
            str(refund.get('cf_refund_id') or ''),
        }
    ]
    if len(matches) != 1:
        raise CashfreeError(
            'Cashfree did not return exactly one refund matching the saved reference.'
        )
    return matches[0]
