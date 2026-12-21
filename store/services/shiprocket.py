"""
Shiprocket API Service — Full 11-Step Shipping Pipeline.

Step 1:  (Manual) Create API User in Shiprocket panel
Step 2:  POST /auth/login            → Get JWT token
Step 3:  GET  /courier/serviceability → Get available couriers + rates
Step 4:  POST /orders/create/adhoc   → Create order on Shiprocket
Step 5:  POST /courier/assign/awb    → Assign courier & get AWB code
Step 6:  POST /courier/generate/pickup → Schedule pickup
Step 7:  POST /manifests/generate    → Generate manifest
Step 8:  POST /manifests/print       → Print manifest (PDF URL)
Step 9:  POST /courier/generate/label → Generate shipping label (PDF URL)
Step 10: POST /orders/print/invoice  → Print invoice (PDF URL)
Step 11: GET  /courier/track/awb/{awb} → Track shipment
"""

import json
import logging
import re
import time
import requests
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist

logger = logging.getLogger(__name__)

SHIPROCKET_BASE_URL = 'https://apiv2.shiprocket.in/v1/external'

# Courier serviceability requires positive parcel weight/dimensions. Products
# without usable metadata fall back to these values (grams / cm) instead of
# blocking booking. Keep in sync with the Product.variant_meta_* model defaults.
#
# The dimensions describe a single watch box, not a shipping carton. They keep
# volumetric weight at or below the 500 g dead weight so Shiprocket's applied
# (chargeable) weight is the real weight instead of an inflated volumetric one.
DEFAULT_PACKAGE_WEIGHT_G = Decimal('500')
DEFAULT_PACKAGE_LENGTH_CM = Decimal('20')
DEFAULT_PACKAGE_BREADTH_CM = Decimal('15')
DEFAULT_PACKAGE_HEIGHT_CM = Decimal('8')

# Shiprocket's volumetric divisor for centimetre measurements.
VOLUMETRIC_DIVISOR = Decimal('5000')

# Catalog sheets store weight in kg (for example 0.5), while parcel defaults
# and older rows store grams (500). Values at or below this threshold are
# interpreted as kilograms; larger values are already grams.
KG_WEIGHT_THRESHOLD = Decimal('20')

# ---------------------------------------------------------------------------
# Token cache — avoid repeated logins
# ---------------------------------------------------------------------------

_token_cache = {'token': None, 'timestamp': 0}
TOKEN_TTL = 3500  # Shiprocket tokens expire in ~3600s, refresh at 3500s


class ShiprocketError(Exception):
    pass


class ShiprocketPermissionError(ShiprocketError):
    pass


# ---------------------------------------------------------------------------
# Step 2: Authentication
# ---------------------------------------------------------------------------

def _get_headers(token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def check_config():
    errors = []
    email = getattr(settings, 'SHIPROCKET_EMAIL', '')
    password = getattr(settings, 'SHIPROCKET_PASSWORD', '')
    api_token = getattr(settings, 'SHIPROCKET_API_TOKEN', '')

    if not api_token:
        if not email:
            errors.append('SHIPROCKET_EMAIL is not set in .env')
        if not password:
            errors.append('SHIPROCKET_PASSWORD is not set in .env')
    else:
        logger.info('Using SHIPROCKET_API_TOKEN instead of email/password')

    return errors


def _login():
    """Step 2: POST /auth/login — returns JWT token."""
    url = f'{SHIPROCKET_BASE_URL}/auth/login'
    email = getattr(settings, 'SHIPROCKET_EMAIL', '')
    password = getattr(settings, 'SHIPROCKET_PASSWORD', '')

    if not email or not password:
        raise ShiprocketError(
            'SHIPROCKET_EMAIL and SHIPROCKET_PASSWORD must be configured in .env'
        )

    payload = {'email': email, 'password': password}

    logger.info('Shiprocket login: POST %s', url)

    try:
        resp = requests.post(url, json=payload, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        token = data.get('token')
        if not token:
            logger.error('Shiprocket login response did not contain a token')
            raise ShiprocketError('Login response did not contain a token')
        logger.info('Shiprocket login success: token received (len=%d)', len(token))
        return token
    except requests.RequestException as e:
        status_code = None
        if hasattr(e, 'response') and e.response is not None:
            status_code = e.response.status_code
        logger.error('Shiprocket login failed (HTTP %s)', status_code or 'connection error')

        if status_code == 403:
            raise ShiprocketPermissionError(
                'Shiprocket login failed (403 Forbidden). '
                'Check that SHIPROCKET_EMAIL/SHIPROCKET_PASSWORD in .env are correct.'
            )
        raise ShiprocketError(
            f'Login failed ({status_code or type(e).__name__}).'
        )


def _get_token():
    """Return cached token, or login if expired/not set."""
    direct_token = getattr(settings, 'SHIPROCKET_API_TOKEN', '')
    if direct_token:
        return direct_token

    now = time.time()
    if _token_cache['token'] and (now - _token_cache['timestamp']) < TOKEN_TTL:
        return _token_cache['token']

    token = _login()
    _token_cache['token'] = token
    _token_cache['timestamp'] = now
    return token


def clear_token_cache():
    """Force re-login on next API call."""
    _token_cache['token'] = None
    _token_cache['timestamp'] = 0


# ---------------------------------------------------------------------------
# Generic HTTP request layer
# ---------------------------------------------------------------------------

def _error_detail(response):
    """Pull the API's own error message out of a failed response, if possible."""
    if response is None:
        return ''
    try:
        data = response.json()
    except (ValueError, TypeError):
        return (getattr(response, 'text', '') or '').strip()[:200]

    if isinstance(data, dict):
        detail = (
            data.get('message')
            or data.get('error')
            or data.get('errors')
            or data.get('detail')
        )
        if isinstance(detail, (dict, list)):
            detail = json.dumps(detail)
        return str(detail)[:300] if detail else ''
    return str(data)[:300]


def _do_request(method, endpoint, payload=None, timeout=20, retry_on_401=True, params=None):
    token = _get_token()
    url = f'{SHIPROCKET_BASE_URL}/{endpoint}'
    headers = _get_headers(token)

    logger.info('Shiprocket %s %s request', method, endpoint)

    try:
        request_kwargs = {'headers': headers, 'timeout': timeout}
        if params:
            request_kwargs['params'] = params
        if payload is not None and method.upper() != 'GET':
            request_kwargs['json'] = payload
        resp = requests.request(method, url, **request_kwargs)

        logger.info('Shiprocket %s %s -> HTTP %s', method, endpoint, resp.status_code)

        # Token expired — clear cache and retry once
        if resp.status_code == 401 and retry_on_401:
            logger.warning('Shiprocket 401 — token expired, re-login and retry')
            clear_token_cache()
            return _do_request(
                method, endpoint, payload, timeout, retry_on_401=False, params=params
            )

        resp.raise_for_status()
        data = resp.json()

        logger.info('Shiprocket %s %s succeeded', method, endpoint)
        return data

    except requests.RequestException as e:
        response = getattr(e, 'response', None)
        status_code = response.status_code if response is not None else None
        detail = _error_detail(response)
        logger.error(
            'Shiprocket %s %s failed (HTTP %s)%s',
            method, endpoint, status_code or 'connection error',
            f': {detail}' if detail else '',
        )

        if status_code == 403:
            raise ShiprocketPermissionError(
                'Shiprocket API user lacks permission for this action. '
                'Go to Shiprocket → Settings → API → Configure → click your API user '
                'and ensure the required module is ENABLED.'
            )
        message = f'{endpoint} failed ({status_code or type(e).__name__}).'
        if detail:
            message = f'{message} {detail}'
        error = ShiprocketError(message)
        error.status_code = status_code
        raise error


def _do_request_raw(method, endpoint, timeout=20):
    """Like _do_request but returns the raw response object (for PDF URLs)."""
    token = _get_token()
    url = f'{SHIPROCKET_BASE_URL}/{endpoint}'
    headers = _get_headers(token)
    logger.info('Shiprocket RAW %s %s', method, endpoint)
    try:
        resp = requests.request(method, url, headers=headers, timeout=timeout, allow_redirects=True)
        logger.info('Shiprocket RAW %s %s -> HTTP %s', method, endpoint, resp.status_code)
        resp.raise_for_status()
        return resp
    except requests.RequestException as e:
        status_code = None
        if hasattr(e, 'response') and e.response is not None:
            status_code = e.response.status_code
        logger.error(
            'Shiprocket RAW %s %s failed (HTTP %s)',
            method, endpoint, status_code or 'connection error',
        )
        raise ShiprocketError(
            f'{endpoint} failed ({status_code or type(e).__name__}).'
        )


# ---------------------------------------------------------------------------
# Step 3: Courier Serviceability
# ---------------------------------------------------------------------------

def _positive_metadata(value, field_name, sku, default=None):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        number = Decimal('0')
    if not number.is_finite() or number <= 0:
        if default is not None:
            fallback = Decimal(str(default))
            logger.warning(
                '%s: invalid %s metadata (%r); using default %s.',
                sku, field_name, value, fallback,
            )
            return fallback
        raise ShiprocketError(
            f'{sku}: missing or invalid {field_name} metadata. '
            'Enter a positive numeric value before booking the shipment.'
        )
    return number


def weight_in_grams(value, sku, default=DEFAULT_PACKAGE_WEIGHT_G):
    """Normalize catalog weight metadata to grams for Shiprocket.

    Excel imports use kilograms (``0.5``), while the parcel defaults and older
    catalog rows use grams (``500``). Keeping this conversion in one place stops
    the API from receiving 0.0005 kg and lets the dead weight match the box.
    """
    grams = _positive_metadata(value, 'weight (grams)', sku, default=default)
    if grams <= KG_WEIGHT_THRESHOLD:
        converted = grams * Decimal('1000')
        logger.info('%s: interpreting weight %s kg as %s g', sku, grams, converted)
        return converted
    return grams


def build_shipment_package(order):
    """Build one parcel from ordered-variant metadata (weight in g, dimensions in cm)."""
    items = order.items.select_related('product', 'variant__product')
    if not items.exists():
        raise ShiprocketError(f'Order {order.order_number} has no items to ship.')

    total_weight_kg = Decimal('0')
    total_length_cm = Decimal('0')
    max_breadth_cm = Decimal('0')
    max_height_cm = Decimal('0')
    total_units = 0

    for item in items:
        if not item.variant_id:
            raise ShiprocketError(
                f'{item.product.name}: an order item has no product variant; '
                'shipment dimensions cannot be validated.'
            )
        if not isinstance(item.quantity, int) or item.quantity <= 0:
            raise ShiprocketError(
                f'{item.variant.sku}: quantity must be a positive whole number.'
            )

        product = item.variant.product
        sku = item.variant.sku or item.sku or str(item.variant_id)
        weight_g = weight_in_grams(
            product.variant_meta_weight,
            sku,
            default=DEFAULT_PACKAGE_WEIGHT_G,
        )
        length_cm = _positive_metadata(
            product.variant_meta_length,
            'length (cm)',
            sku,
            default=DEFAULT_PACKAGE_LENGTH_CM,
        )
        breadth_cm = _positive_metadata(
            product.variant_meta_breadth,
            'breadth (cm)',
            sku,
            default=DEFAULT_PACKAGE_BREADTH_CM,
        )
        height_cm = _positive_metadata(
            product.variant_meta_height,
            'height (cm)',
            sku,
            default=DEFAULT_PACKAGE_HEIGHT_CM,
        )

        total_weight_kg += weight_g * item.quantity / Decimal('1000')
        total_length_cm += length_cm * item.quantity
        max_breadth_cm = max(max_breadth_cm, breadth_cm)
        max_height_cm = max(max_height_cm, height_cm)
        total_units += item.quantity

    volumetric_weight_kg = (
        total_length_cm * max_breadth_cm * max_height_cm / VOLUMETRIC_DIVISOR
    )
    return {
        'weight_kg': total_weight_kg,
        'length_cm': total_length_cm,
        'breadth_cm': max_breadth_cm,
        'height_cm': max_height_cm,
        'volumetric_weight_kg': volumetric_weight_kg,
        'chargeable_weight_kg': max(total_weight_kg, volumetric_weight_kg),
        'units': total_units,
    }


def _digits(value):
    return re.sub(r'\D', '', str(value or ''))


def _normalized_text(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').lower())


def _pickup_locations(response):
    data = response.get('data', response) if isinstance(response, dict) else response
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ('shipping_address', 'pickup_locations', 'pickup_location'):
            locations = data.get(key)
            if isinstance(locations, list):
                return locations
    return []


def get_registered_pickup_locations():
    """Return Shiprocket's registered pickup locations; never create one implicitly."""
    response = _do_request('GET', 'settings/company/pickup')
    locations = _pickup_locations(response)
    if not locations:
        raise ShiprocketError(
            'Shiprocket returned no registered pickup locations. Register and verify '
            'the store address in Shiprocket, then set its pickup location in the store record.'
        )
    return locations


def _store_pickup_payload(store):
    pickup_name = (
        (store.shiprocket_pickup_location or '').strip()
        or (store.store_code or '').strip()
        or store.store_id.strip()
    )
    phone = (store.contact_number or store.phone or '').strip()
    required = {
        'manager name': store.manager_name,
        'email': store.email,
        'address': store.address,
        'city': store.city,
        'state': store.state,
        'PIN code': store.pincode,
        'contact mobile number': phone,
    }
    missing = [label for label, value in required.items() if not str(value or '').strip()]
    if missing:
        raise ShiprocketError(
            f'Store {store.store_id} is missing {", ".join(missing)}. '
            'Complete its pickup details before creating a shipment.'
        )
    if not re.fullmatch(r'\d{6}', str(store.pincode).strip()):
        raise ShiprocketError(
            f'Store {store.store_id} must have a valid six-digit pickup PIN code.'
        )
    phone_digits = _digits(phone)
    if len(phone_digits) == 12 and phone_digits.startswith('91'):
        phone_digits = phone_digits[2:]
    if len(phone_digits) != 10:
        raise ShiprocketError(
            f'Store {store.store_id} must have a valid pickup mobile number.'
        )
    return pickup_name, {
        'pickup_location': pickup_name,
        'name': store.manager_name.strip(),
        'email': store.email.strip(),
        'phone': phone_digits,
        'address': store.address.strip(),
        'address_2': '',
        'city': store.city.strip(),
        'state': store.state.strip(),
        'country': 'India',
        'pin_code': str(store.pincode).strip(),
    }


def sync_store_pickup_location(store):
    """Create or update Shiprocket's pickup location from the assigned store."""
    if store is None:
        raise ShiprocketError('This order has no assigned fulfillment store.')

    pickup_name, payload = _store_pickup_payload(store)
    original_pickup_name = store.shiprocket_pickup_location
    store.shiprocket_pickup_location = pickup_name
    current_locations = _pickup_locations(
        _do_request('GET', 'settings/company/pickup')
    )
    matching_location = next(
        (
            item for item in current_locations
            if isinstance(item, dict)
            and str(
                item.get('pickup_location')
                or item.get('pickup_location_name')
                or ''
            ).strip().casefold() == pickup_name.casefold()
        ),
        None,
    )

    if matching_location:
        try:
            resolve_store_pickup_location(
                store,
                registered_locations=[matching_location],
            )
        except ShiprocketError:
            endpoint = 'settings/company/updatepickup'
        else:
            endpoint = ''
    else:
        endpoint = 'settings/company/addpickup'

    if endpoint:
        result = _do_request('POST', endpoint, payload)
        if isinstance(result, dict) and (
            result.get('success') is False
            or str(result.get('status', '')).strip().lower()
            in ('false', 'failed', 'error', '0')
        ):
            raise ShiprocketError(
                result.get('message')
                or f'Shiprocket did not confirm pickup location sync for store {store.store_id}.'
            )
        current_locations = _pickup_locations(
            _do_request('GET', 'settings/company/pickup')
        )
        resolve_store_pickup_location(store, registered_locations=current_locations)

    if original_pickup_name != pickup_name:
        store.save(update_fields=['shiprocket_pickup_location', 'updated_at'])
    return pickup_name


def resolve_store_pickup_location(store, registered_locations=None):
    if store is None:
        raise ShiprocketError('This order has no assigned fulfillment store.')

    pickup_name = (store.shiprocket_pickup_location or '').strip()
    pickup_phone = store.contact_number or store.phone
    required_store_fields = {
        'address': store.address,
        'city': store.city,
        'state': store.state,
        'PIN code': store.pincode,
        'contact mobile number': pickup_phone,
        'email': store.email,
        'registered Shiprocket pickup location name': pickup_name,
    }
    missing = [label for label, value in required_store_fields.items() if not str(value or '').strip()]
    if missing:
        raise ShiprocketError(
            f'Store {store.store_id} is missing {", ".join(missing)}. '
            'Complete its pickup details before creating a shipment.'
        )
    if not re.fullmatch(r'\d{6}', str(store.pincode).strip()):
        raise ShiprocketError(
            f'Store {store.store_id} must have a valid six-digit pickup PIN code.'
        )
    store_phone_digits = _digits(pickup_phone)
    if len(store_phone_digits) == 12 and store_phone_digits.startswith('91'):
        store_phone_digits = store_phone_digits[2:]
    if len(store_phone_digits) != 10:
        raise ShiprocketError(
            f'Store {store.store_id} must have a valid 10-digit pickup mobile number.'
        )

    locations = registered_locations
    if locations is None:
        locations = get_registered_pickup_locations()
    location = next(
        (
            item for item in locations
            if isinstance(item, dict)
            and str(item.get('pickup_location') or item.get('pickup_location_name') or '').strip().casefold()
            == pickup_name.casefold()
        ),
        None,
    )
    if location is None:
        raise ShiprocketError(
            f'Pickup location "{pickup_name}" for store {store.store_id} is not registered '
            'in Shiprocket. Register and verify this store as a pickup location in Shiprocket, '
            'then save its exact pickup location name on the store.'
        )

    registered_pin = str(
        location.get('pin_code') or location.get('pincode') or location.get('postcode') or ''
    ).strip()
    registered_phone = _digits(
        location.get('phone') or location.get('contact_number') or location.get('mobile')
    )
    if len(registered_phone) == 12 and registered_phone.startswith('91'):
        registered_phone = registered_phone[2:]
    registered_city = _normalized_text(location.get('city'))
    registered_state = _normalized_text(location.get('state'))
    registered_address = _normalized_text(
        ' '.join(filter(None, [
            location.get('address'),
            location.get('address_2'),
            location.get('address2'),
        ]))
    )
    registered_email = str(location.get('email') or '').strip().casefold()

    mismatches = []
    if registered_pin != str(store.pincode).strip():
        mismatches.append('PIN code')
    if registered_phone != store_phone_digits:
        mismatches.append('mobile number')
    registered_name = str(
        location.get('name') or location.get('contact_name') or ''
    ).strip()
    if registered_name and _normalized_text(registered_name) != _normalized_text(store.manager_name):
        mismatches.append('contact name')
    if registered_city != _normalized_text(store.city):
        mismatches.append('city')
    if registered_state != _normalized_text(store.state):
        mismatches.append('state')
    store_address = _normalized_text(store.address)
    if not registered_address or not (
        registered_address in store_address or store_address in registered_address
    ):
        mismatches.append('address')
    if registered_email and registered_email != store.email.strip().casefold():
        mismatches.append('email')

    if mismatches:
        raise ShiprocketError(
            f'Shiprocket pickup location "{pickup_name}" does not match store '
            f'{store.store_id} ({", ".join(mismatches)}). Update the store details or '
            'correct the registered pickup location before booking.'
        )
    return pickup_name


def _registered_pickup_for_quote():
    """Pick a registered pickup location to use only for a courier rate quote."""
    locations = get_registered_pickup_locations()
    primary = next(
        (
            item for item in locations
            if isinstance(item, dict) and item.get('is_primary_location')
        ),
        None,
    )
    if primary is not None:
        return primary
    return next(
        (
            item for item in locations
            if isinstance(item, dict)
            and re.fullmatch(
                r'\d{6}',
                str(item.get('pin_code') or item.get('pincode') or '').strip(),
            )
        ),
        None,
    )


def _payment_is_cod(order):
    payment_method = str(getattr(order, 'payment_method', 'prepaid')).strip().lower()
    if payment_method not in ('prepaid', 'cod'):
        raise ShiprocketError(
            f'Order {order.order_number} has an unsupported payment method.'
        )
    return payment_method == 'cod'


def get_courier_serviceability(
    order, pincode=None, weight=None, cod=None, package=None, pickup_location=None,
):
    """Step 3: GET /courier/serviceability/ — get available couriers + shipping charges.

    Returns a list of courier options with estimated delivery and cost.
    """
    delivery_pincode = pincode or order.shipping_zipcode
    if not re.fullmatch(r'\d{6}', str(delivery_pincode or '').strip()):
        raise ShiprocketError('The customer delivery PIN code must contain six digits.')
    if package is None:
        package = build_shipment_package(order)
    pickup_postcode = str(getattr(order.assigned_store, 'pincode', '') or '').strip()
    if not re.fullmatch(r'\d{6}', pickup_postcode):
        raise ShiprocketError('The assigned store must have a valid six-digit pickup PIN code.')
    if pickup_location is None:
        try:
            resolve_store_pickup_location(order.assigned_store)
        except ShiprocketError:
            # A rate quote only needs a registered pickup postcode. If this
            # store's pickup is not registered yet, use a registered location
            # for the quote; booking still requires the store's own pickup.
            fallback = _registered_pickup_for_quote()
            if fallback is None:
                raise
            logger.warning(
                'Store %s has no registered Shiprocket pickup; quoting from %s.',
                order.assigned_store.store_id,
                fallback.get('pickup_location') or fallback.get('pickup_location_name'),
            )
            fallback_pin = str(
                fallback.get('pin_code') or fallback.get('pincode') or fallback.get('postcode') or ''
            ).strip()
            if re.fullmatch(r'\d{6}', fallback_pin):
                pickup_postcode = fallback_pin
    is_cod = _payment_is_cod(order) if cod is None else bool(int(cod))
    params = {
        'pickup_postcode': pickup_postcode,
        'delivery_postcode': delivery_pincode,
        'weight': float(weight) if weight is not None else float(package['weight_kg']),
        'length': float(package['length_cm']),
        'breadth': float(package['breadth_cm']),
        'height': float(package['height_cm']),
        'cod': int(is_cod),
    }

    return _do_request(
        'GET', 'courier/serviceability/', timeout=20, params=params
    )


def _delivery_days(courier):
    for key in ('estimated_delivery_days', 'delivery_days', 'etd'):
        match = re.search(r'\d+(?:\.\d+)?', str(courier.get(key) or ''))
        if match:
            return Decimal(match.group())
    return Decimal('Infinity')


def select_lowest_cost_courier(response, payment_is_cod=False):
    data = response.get('data', response) if isinstance(response, dict) else {}
    options = data.get('available_courier_companies', []) if isinstance(data, dict) else []
    eligible = []
    for option in options:
        if not isinstance(option, dict):
            continue
        courier_id = option.get('courier_company_id')
        try:
            rate = Decimal(str(option.get('rate')))
            cod_charge = Decimal(str(option.get('cod_charges') or 0))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if not rate.is_finite() or rate < 0 or not courier_id:
            continue
        if not cod_charge.is_finite() or cod_charge < 0:
            continue
        total_cost = rate + (cod_charge if payment_is_cod else Decimal('0'))
        eligible.append({
            'courier_id': str(courier_id),
            'courier_name': option.get('courier_name') or option.get('courier_company') or '',
            'rate': rate,
            'cod_charge': cod_charge if payment_is_cod else Decimal('0'),
            'total_cost': total_cost,
            'estimated_delivery_days': _delivery_days(option),
        })
    if not eligible:
        raise ShiprocketError(
            'Shiprocket returned no eligible courier with a valid rate for this store, '
            'destination, package, and payment type. Check serviceability or choose an '
            'eligible courier manually in Shiprocket before retrying.'
        )
    return min(
        eligible,
        key=lambda courier: (
            courier['total_cost'],
            courier['estimated_delivery_days'],
            courier['courier_id'],
        ),
    )


# ---------------------------------------------------------------------------
# Step 4: Create Order
# ---------------------------------------------------------------------------

def create_order(order, package=None, pickup_location=None):
    """Step 4: POST /orders/create/adhoc — create order on Shiprocket."""
    package = package or build_shipment_package(order)
    pickup_location = pickup_location or resolve_store_pickup_location(order.assigned_store)
    items_data = []
    subtotal = Decimal('0')
    for item in order.items.all():
        subtotal += item.price * item.quantity
        sku = item.sku or (item.variant.sku if item.variant else '') or item.product.sku
        if not sku:
            sku = f'{order.order_number}-{item.product_id}'
            item.sku = sku
            item.save(update_fields=['sku'])

        item_data = {
            'name': item.product.name[:100],
            'sku': sku,
            'units': item.quantity,
            'selling_price': float(item.price),
            'discount': 0,
        }
        if item.product.hsn_code:
            item_data['hsn'] = item.product.hsn_code
        items_data.append(item_data)
    if not items_data:
        raise ShiprocketError(f'Order {order.order_number} has no items to ship.')

    customer_name = (order.customer_name or '').strip()
    if not customer_name:
        customer_name = order.user.get_full_name().strip() or order.user.username
    name_parts = customer_name.split(maxsplit=1)
    customer_first_name = name_parts[0]
    customer_last_name = name_parts[1] if len(name_parts) > 1 else ''
    customer_phone = order.customer_mobile
    if not customer_phone:
        try:
            customer_phone = order.user.profile.phone
        except ObjectDoesNotExist:
            customer_phone = ''
    if not customer_phone:
        raise ShiprocketError(
            f'Order {order.order_number} has no customer phone number for Shiprocket.'
        )

    payload = {
        'order_id': order.order_number,
        'order_date': order.created_at.strftime('%Y-%m-%d %H:%M'),
        'pickup_location': pickup_location,
        'billing_customer_name': customer_first_name,
        'billing_last_name': customer_last_name,
        'billing_address': order.shipping_address[:250],
        'billing_city': order.shipping_city,
        'billing_state': order.shipping_state,
        'billing_pincode': order.shipping_zipcode,
        'billing_country': order.shipping_country,
        'billing_email': order.user.email,
        'billing_phone': customer_phone,
        'shipping_is_billing': True,
        'shipping_customer_name': customer_first_name,
        'shipping_last_name': customer_last_name,
        'shipping_address': order.shipping_address[:250],
        'shipping_city': order.shipping_city,
        'shipping_state': order.shipping_state,
        'shipping_pincode': order.shipping_zipcode,
        'shipping_country': order.shipping_country,
        'shipping_email': order.user.email,
        'shipping_phone': customer_phone,
        'order_items': items_data,
        'payment_method': 'COD' if _payment_is_cod(order) else 'Prepaid',
        'sub_total': float(subtotal),
        'length': float(package['length_cm']),
        'breadth': float(package['breadth_cm']),
        'height': float(package['height_cm']),
        'weight': float(package['weight_kg']),
    }
    if _payment_is_cod(order):
        payload['cod_amount'] = float(order.total_amount)

    return _do_request('POST', 'orders/create/adhoc', payload)


# ---------------------------------------------------------------------------
# Step 5: Assign AWB (courier assignment)
# ---------------------------------------------------------------------------

def assign_awb(shipment_id, courier_id=None):
    """Step 5: POST /courier/assign/awb using an explicitly rate-checked courier."""
    if not courier_id:
        raise ShiprocketError(
            'A rate-checked courier ID is required; automatic courier selection is disabled.'
        )
    payload = {'shipment_id': shipment_id}
    payload['courier_id'] = courier_id
    return _do_request('POST', 'courier/assign/awb', payload)


# ---------------------------------------------------------------------------
# Step 6: Generate Pickup
# ---------------------------------------------------------------------------

def generate_pickup(shipment_ids):
    """Step 6: POST /courier/generate/pickup — schedule courier pickup.

    Args:
        shipment_ids: list of shipment IDs (or single int/str)
    """
    if not isinstance(shipment_ids, list):
        shipment_ids = [shipment_ids]

    payload = {
        'shipment_id': shipment_ids,
    }
    return _do_request('POST', 'courier/generate/pickup', payload)


def _id_list(ids):
    """Normalize one ID (or a list/CSV string of IDs) for Shiprocket JSON bodies.

    Shiprocket validates these fields as integer arrays; our Order model stores
    the IDs as strings, so numeric strings must be converted before sending.
    """
    if ids is None:
        return []
    if isinstance(ids, (list, tuple, set)):
        values = list(ids)
    elif isinstance(ids, str) and ',' in ids:
        values = ids.split(',')
    else:
        values = [ids]

    normalized = []
    for value in values:
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        try:
            normalized.append(int(value))
        except (TypeError, ValueError):
            # Keep non-numeric identifiers intact instead of silently dropping
            # them; Shiprocket will report a validation error if they are invalid.
            normalized.append(value)
    return normalized


# ---------------------------------------------------------------------------
# Step 7: Generate Manifest
# ---------------------------------------------------------------------------

def generate_manifest(shipment_ids):
    """Step 7: POST /manifests/generate — shipment_id must be an integer array."""
    ids = _id_list(shipment_ids)
    if not ids:
        raise ShiprocketError('No shipment_id available to generate a manifest.')

    try:
        return _do_request('POST', 'manifests/generate', {'shipment_id': ids})
    except ShiprocketError as exc:
        # Shiprocket answers 400 when a manifest already exists for one of the
        # shipments. That is not fatal: the print call can still fetch the PDF.
        if getattr(exc, 'status_code', None) == 400 and 'already' in str(exc).lower():
            logger.info('Manifest already generated for %s: %s', ids, exc)
            return {}
        raise


# ---------------------------------------------------------------------------
# Step 8: Print Manifest
# ---------------------------------------------------------------------------

def print_manifest(order_ids):
    """Step 8: POST /manifests/print — order_ids must be an integer array."""
    ids = _id_list(order_ids)
    if not ids:
        raise ShiprocketError('No Shiprocket order id available to print a manifest.')
    return _do_request('POST', 'manifests/print', {'order_ids': ids})


# ---------------------------------------------------------------------------
# Step 9: Generate Label
# ---------------------------------------------------------------------------

def generate_label(shipment_id):
    """Step 9: POST /courier/generate/label — shipment_id must be an integer array."""
    ids = _id_list(shipment_id)
    if not ids:
        raise ShiprocketError('No shipment_id available to generate a label.')
    return _do_request('POST', 'courier/generate/label', {'shipment_id': ids})


# ---------------------------------------------------------------------------
# Step 10: Print Invoice
# ---------------------------------------------------------------------------

def print_invoice(order_id):
    """Step 10: POST /orders/print/invoice — ids must be an integer array."""
    ids = _id_list(order_id)
    if not ids:
        raise ShiprocketError('No Shiprocket order id available to print an invoice.')
    return _do_request('POST', 'orders/print/invoice', {'ids': ids})


def cancel_shiprocket_order(shiprocket_order_id):
    """Cancel an order in Shiprocket using its Shiprocket order ID."""
    if not shiprocket_order_id:
        raise ShiprocketError('No Shiprocket order ID to cancel')

    try:
        order_id = int(shiprocket_order_id)
    except (TypeError, ValueError) as exc:
        raise ShiprocketError('Invalid Shiprocket order ID') from exc

    result = _do_request('POST', 'orders/cancel', {'ids': [order_id]})
    if result.get('status') in (False, 0, '0', 'failed', 'error'):
        raise ShiprocketError(
            result.get('message') or 'Shiprocket did not confirm order cancellation'
        )
    return result


# ---------------------------------------------------------------------------
# Step 11: Track Shipment
# ---------------------------------------------------------------------------

def track_awb(awb_code):
    """Step 11: GET /courier/track/awb/{awb_code} — track by AWB."""
    awb_path = requests.utils.quote(str(awb_code), safe='')
    return _do_request('GET', f'courier/track/awb/{awb_path}', timeout=15)


def track_shipment(shipment_id):
    """Alternative tracking by shipment_id."""
    return _do_request('GET', f'shipments/track?shipment_id={shipment_id}', timeout=15)


# ---------------------------------------------------------------------------
# Legacy aliases (kept for backward compatibility)
# ---------------------------------------------------------------------------

def generate_awb(shipment_id, courier_id=None):
    """Backward-compatible alias requiring an explicitly selected courier."""
    return assign_awb(shipment_id, courier_id=courier_id)


def label(shipment_id):
    """Alias for generate_label."""
    return generate_label(shipment_id)


def invoice(order_id):
    """Alias for print_invoice."""
    return print_invoice(order_id)


def create_shipment(order_id, shiprocket_order_id):
    """Create shipment (forward) — used when create_order doesn't return shipment_id."""
    payload = {
        'shipment_id': shiprocket_order_id,
        'order_id': order_id,
    }
    return _do_request('POST', 'shipments/create/forward', payload)


# ---------------------------------------------------------------------------
# Full Pipeline: process_shipment (Steps 4→5→6→7→8→9→10)
# ---------------------------------------------------------------------------

def process_shipment(order):
    """Create a store-specific Shiprocket shipment using the lowest current rate."""
    logger.info('process_shipment: starting full pipeline for %s', order.order_number)
    shiprocket_order_id = order.shiprocket_order_id
    shipment_id = order.shipment_id
    package = None
    pickup_location = ''
    selected_courier = None

    if not order.awb_code:
        package = build_shipment_package(order)
        pickup_location = sync_store_pickup_location(order.assigned_store)
        try:
            previous_response = json.loads(order.shiprocket_response or '{}')
        except (TypeError, ValueError):
            previous_response = {}
        previous_store_id = previous_response.get('assigned_store_id')
        if previous_store_id and str(previous_store_id) != str(order.assigned_store_id):
            raise ShiprocketError(
                'The assigned store changed after this Shiprocket order was created. '
                'Cancel and reallocate the existing shipment before retrying.'
            )
        previous_pickup_name = previous_response.get('pickup_location')
        if previous_pickup_name and previous_pickup_name.casefold() != pickup_location.casefold():
            raise ShiprocketError(
                'The registered pickup location changed after this Shiprocket order was '
                'created. Cancel the existing shipment before using a different pickup.'
            )

        serviceability = get_courier_serviceability(
            order,
            package=package,
            pickup_location=pickup_location,
        )
        selected_courier = select_lowest_cost_courier(
            serviceability,
            payment_is_cod=_payment_is_cod(order),
        )
        order.courier_id = selected_courier['courier_id']
        order.courier_name = selected_courier['courier_name']
        order.estimated_shipping_cost = selected_courier['total_cost']
        order.save(update_fields=[
            'courier_id', 'courier_name', 'estimated_shipping_cost',
        ])

    if not shiprocket_order_id:
        if package is None:
            raise ShiprocketError('Shipment package data is unavailable.')
        logger.info('Creating Shiprocket order %s for store %s', order.order_number, order.assigned_store_id)
        step4 = create_order(order, package=package, pickup_location=pickup_location)
        shiprocket_order_id = step4.get('order_id', '')
        shipment_id = step4.get('shipment_id', '')
        if not shiprocket_order_id:
            raise ShiprocketError(
                f'Shiprocket did not return an order ID for {order.order_number}.'
            )
        order.shiprocket_order_id = str(shiprocket_order_id) if shiprocket_order_id else ''
        order.shipment_id = str(shipment_id) if shipment_id else ''
        order.shipping_status = 'shipment_created'
        try:
            shiprocket_data = json.loads(order.shiprocket_response or '{}')
        except (TypeError, ValueError):
            shiprocket_data = {}
        shiprocket_data.update({
            'shiprocket_order_id': str(shiprocket_order_id),
            'shipment_id': str(shipment_id or ''),
            'assigned_store_id': order.assigned_store_id,
            'pickup_location': pickup_location,
            'package': {
                key: str(value) for key, value in package.items()
            },
            'selected_courier_id': selected_courier['courier_id'],
            'estimated_shipping_cost': str(selected_courier['total_cost']),
        })
        order.shiprocket_response = json.dumps(shiprocket_data)
        order.save(update_fields=[
            'shiprocket_order_id', 'shipment_id', 'shipping_status', 'shiprocket_response',
        ])
        logger.info('Shiprocket order created for %s', order.order_number)

    if not shipment_id:
        if not shiprocket_order_id:
            raise ShiprocketError('No Shiprocket order ID is available to create the shipment.')
        step4b = create_shipment(order.order_number, shiprocket_order_id)
        shipment_id = step4b.get('shipment_id', '')
        order.shipment_id = str(shipment_id) if shipment_id else ''
        order.save(update_fields=['shipment_id'])

    if not shipment_id:
        raise ShiprocketError('No shipment_id after creating order/shipment')

    if not order.awb_code:
        if selected_courier is None:
            raise ShiprocketError(
                'No courier was selected from live serviceability rates. Retry after checking rates.'
            )
        logger.info(
            'Assigning rate-checked courier %s to shipment %s',
            selected_courier['courier_id'], shipment_id,
        )
        step5 = assign_awb(shipment_id, courier_id=selected_courier['courier_id'])
        awb_response = step5.get('response', step5)
        if isinstance(awb_response, dict) and isinstance(awb_response.get('data'), dict):
            awb_response = awb_response['data']
        order.awb_code = awb_response.get('awb_code', '')
        order.courier_name = awb_response.get(
            'courier_name',
            awb_response.get('courier_company', selected_courier['courier_name']),
        ) or selected_courier['courier_name']
        if not order.awb_code:
            raise ShiprocketError(
                f'Shiprocket did not assign an AWB to order {order.order_number} '
                f'for selected courier {selected_courier["courier_name"] or selected_courier["courier_id"]}.'
            )
        order.tracking_number = order.awb_code
        order.tracking_url = awb_response.get(
            'tracking_url', awb_response.get('track_url', '')
        )
        order.courier_id = str(
            awb_response.get('courier_company_id') or selected_courier['courier_id']
        )
        order.save(update_fields=[
            'awb_code', 'courier_name', 'courier_id', 'tracking_number', 'tracking_url',
        ])

    if not order.pickup_status or order.pickup_status == 'failed':
        try:
            step6 = generate_pickup(shipment_id)
            pickup_response = step6.get('response', {})
            if isinstance(pickup_response, dict):
                order.pickup_status = pickup_response.get('status', 'scheduled')
            else:
                order.pickup_status = 'scheduled'
            order.save(update_fields=['pickup_status'])
        except ShiprocketError as exc:
            order.pickup_status = 'failed'
            order.save(update_fields=['pickup_status'])
            raise ShiprocketError(
                f'Courier {order.courier_name} was assigned to {order.order_number}, '
                f'but pickup scheduling failed: {exc}'
            ) from exc

    try:
        shiprocket_data = json.loads(order.shiprocket_response or '{}')
    except (TypeError, ValueError):
        shiprocket_data = {}
    manifest_url = shiprocket_data.get('manifest_url', '')
    try:
        generate_manifest(shipment_id)
    except ShiprocketError as e:
        logger.warning('Step 7 failed (non-fatal): %s', e)

    try:
        step8 = print_manifest(shiprocket_order_id)
        manifest_url = step8.get('manifest_url', manifest_url)
    except ShiprocketError as e:
        logger.warning('Step 8 failed (non-fatal): %s', e)

    try:
        step9 = generate_label(shipment_id)
        label_url = step9.get('label_url', '')
        order.label_url = label_url
        order.save(update_fields=['label_url'])
    except ShiprocketError as e:
        logger.warning('Step 9 failed (non-fatal): %s', e)

    try:
        step10 = print_invoice(shiprocket_order_id)
        invoice_url = step10.get('invoice_url', '')
        order.invoice_url = invoice_url
        order.save(update_fields=['invoice_url'])
    except ShiprocketError as e:
        logger.warning('Step 10 failed (non-fatal): %s', e)

    shiprocket_data.update({
        'shiprocket_order_id': str(shiprocket_order_id),
        'shipment_id': str(shipment_id),
        'awb_code': order.awb_code,
        'courier_name': order.courier_name,
        'courier_id': order.courier_id,
        'estimated_shipping_cost': (
            str(order.estimated_shipping_cost) if order.estimated_shipping_cost is not None else ''
        ),
        'manifest_url': manifest_url,
        'label_url': order.label_url,
        'invoice_url': order.invoice_url,
    })
    order.shiprocket_response = json.dumps(shiprocket_data)
    order.save(update_fields=['shiprocket_response'])

    logger.info('process_shipment: completed for %s', order.order_number)
    return True


# ---------------------------------------------------------------------------
# Tracking sync
# ---------------------------------------------------------------------------

# Shiprocket returns different status shapes across its tracking endpoints:
# the AWB endpoint uses `tracking_data` with a numeric `shipment_status` and a
# textual `shipment_track[0].current_status`, while other responses use `data`
# with a textual `shipment_status`. Normalise both to Order.shipping_status.
SHIPMENT_STATUS_ALIASES = {
    'NEW': 'shipment_created',
    'CREATED': 'shipment_created',
    'SHIPMENT CREATED': 'shipment_created',
    'ORDER CREATED': 'shipment_created',
    'BOOKED': 'shipment_created',
    'PICKUP': 'picked_up',
    'PICKED': 'picked_up',
    'PICKED UP': 'picked_up',
    'PICKUP COMPLETE': 'picked_up',
    'IN TRANSIT': 'in_transit',
    'TRANSIT': 'in_transit',
    'SHIPPED': 'in_transit',
    'OUT FOR DELIVERY': 'out_for_delivery',
    'OFD': 'out_for_delivery',
    'DELIVERED': 'delivered',
    'DELIVERY COMPLETE': 'delivered',
    'RTO': 'rto',
    'RETURN TO ORIGIN': 'rto',
    'RTO DELIVERED': 'rto',
    'RETURNED': 'rto',
    'CANCELLED': 'cancelled',
    'CANCELED': 'cancelled',
}

# Used only when a response contains a numeric status id without text.
SHIPMENT_STATUS_CODES = {
    1: 'shipment_created',
    2: 'shipment_created',  # pickup scheduled
    6: 'in_transit',
    7: 'out_for_delivery',
    8: 'delivered',
    9: 'rto',
    10: 'cancelled',
    11: 'rto',
    42: 'picked_up',  # returned by the AWB tracking endpoint for picked up
}

SHIPMENT_STATUS_ORDER = [
    'shipment_created', 'picked_up', 'in_transit', 'out_for_delivery', 'delivered',
]


def _normalize_status_text(value):
    if value in (None, '', 'NA', 'N/A') or isinstance(value, bool):
        return ''
    return re.sub(r'[\s_\-]+', ' ', str(value).strip()).upper()


def _map_shipping_status(value):
    """Return the Order.shipping_status value for a Shiprocket status."""
    text = _normalize_status_text(value)
    if not text:
        return ''
    if text.isdigit():
        return SHIPMENT_STATUS_CODES.get(int(text), '')
    return SHIPMENT_STATUS_ALIASES.get(text, '')


def _tracking_payload(response):
    """Unwrap the live `tracking_data` and legacy `data` response shapes."""
    if not isinstance(response, dict):
        return {}
    payload = response.get('data')
    if not isinstance(payload, dict):
        payload = response.get('tracking_data')
    if not isinstance(payload, dict):
        # Some endpoints return the tracking fields at the top level.
        payload = response
    nested = payload.get('tracking_data')
    if isinstance(nested, dict):
        payload = nested
    return payload


def _tracking_status_candidates(payload):
    """Yield status fields from most to least reliable."""
    track = payload.get('shipment_track')
    if isinstance(track, dict):
        track = [track]
    if isinstance(track, list):
        for item in track:
            if not isinstance(item, dict):
                continue
            for key in ('current_status', 'shipment_status', 'status'):
                if item.get(key):
                    yield item[key]
            for key in ('current_status_id', 'shipment_status_id'):
                if item.get(key) not in (None, '', 'NA'):
                    yield item[key]

    for key in ('shipment_status', 'current_status', 'status'):
        if payload.get(key) not in (None, '', 'NA'):
            yield payload[key]

    activities = payload.get('shipment_track_activities')
    if isinstance(activities, list):
        for item in activities[:10]:
            if not isinstance(item, dict):
                continue
            for key in ('sr-status-label', 'status_label', 'activity'):
                if item.get(key):
                    yield item[key]
            if item.get('sr-status') not in (None, '', 'NA'):
                yield item['sr-status']


def _latest_tracking_location(payload):
    activities = payload.get('shipment_track_activities')
    if isinstance(activities, list):
        for item in activities:
            if isinstance(item, dict) and item.get('location'):
                return str(item['location'])
    return ''


def sync_tracking_status(order):
    """Fetch latest tracking from Shiprocket and update the order."""
    if not order.awb_code and not order.shipment_id:
        raise ShiprocketError('No AWB code or shipment_id to track')

    logger.info(
        'sync_tracking_status: fetching for %s (AWB=%s, shipment_id=%s)',
        order.order_number, order.awb_code, order.shipment_id
    )

    data = None
    # Try AWB tracking first (Step 11)
    if order.awb_code:
        try:
            data = track_awb(order.awb_code)
        except ShiprocketError as e:
            logger.warning('AWB tracking failed: %s — trying shipment_id', e)

    # Fallback to shipment_id tracking
    if data is None and order.shipment_id:
        try:
            data = track_shipment(order.shipment_id)
        except ShiprocketError as e:
            logger.error('Shipment tracking also failed: %s', e)
            raise

    if data is None:
        raise ShiprocketError('All tracking methods failed')

    payload = _tracking_payload(data)
    if (
        _normalize_status_text(payload.get('track_status')) in ('0', 'FALSE')
        and order.shipment_id
    ):
        # The AWB exists but Shiprocket has not published tracking yet.
        try:
            data = track_shipment(order.shipment_id)
            payload = _tracking_payload(data)
        except ShiprocketError as e:
            logger.warning('Shipment tracking fallback failed: %s', e)
    if _normalize_status_text(payload.get('track_status')) in ('0', 'FALSE'):
        raise ShiprocketError('Shiprocket has no tracking data yet for this shipment')

    previous_status = order.shipping_status
    new_status = ''
    raw_status = ''
    for candidate in _tracking_status_candidates(payload):
        mapped = _map_shipping_status(candidate)
        if mapped:
            new_status = mapped
            raw_status = _normalize_status_text(candidate)
            break

    if not new_status:
        new_status = previous_status
    elif (
        new_status in SHIPMENT_STATUS_ORDER
        and previous_status in SHIPMENT_STATUS_ORDER
        and SHIPMENT_STATUS_ORDER.index(new_status) < SHIPMENT_STATUS_ORDER.index(previous_status)
    ):
        # A stale tracking response must not move a live shipment backwards.
        new_status = previous_status
        raw_status = ''

    track = payload.get('shipment_track')
    if isinstance(track, list) and track and isinstance(track[0], dict):
        track = track[0]
    elif not isinstance(track, dict):
        track = {}

    order.shipping_status = new_status
    order.tracking_number = (
        payload.get('awb_code') or track.get('awb_code') or order.tracking_number
    )
    order.tracking_url = (
        payload.get('track_url') or payload.get('tracking_url') or order.tracking_url
    )

    # Keep manifest/label/invoice URLs saved when the shipment was created.
    try:
        shiprocket_data = json.loads(order.shiprocket_response or '{}')
    except (TypeError, ValueError):
        shiprocket_data = {}
    shiprocket_data['tracking'] = payload
    order.shiprocket_response = json.dumps(shiprocket_data)

    update_fields = ['shipping_status', 'tracking_number', 'tracking_url', 'shiprocket_response']

    if new_status == 'delivered':
        order.status = 'delivered'
        update_fields.append('status')

    order.save(update_fields=update_fields)

    if new_status != previous_status:
        from store.models import TrackingHistory
        TrackingHistory.objects.create(
            order=order,
            status=new_status or 'unknown',
            location=_latest_tracking_location(payload),
            remarks=f'Shiprocket status: {raw_status or "unknown"}',
        )

    logger.info(
        'sync_tracking_status: %s -> %s (AWB=%s)',
        order.order_number, new_status, order.tracking_number
    )
    # Normalised shape keeps `shipment_data.data.*` working in the tracking page.
    return {'data': payload}
