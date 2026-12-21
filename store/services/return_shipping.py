"""Delivery-partner abstraction for reverse pickup.

Every provider implements three operations used by the return workflow:

* ``quote``  — live reverse-pickup availability and rate for a PIN code pair
* ``book_pickup`` — book the reverse pickup after payment confirmation
* ``track``  — current reverse shipment status

New logistics partners can be connected by adding their provider class to
``settings.RETURN_SHIPPING_PROVIDERS``. No customer-facing order is created
here: the original Order ID and the internal Return ID are the only references
sent to/from providers.
"""

import json
import logging
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import quote as url_quote

import requests
from django.conf import settings
from django.utils.module_loading import import_string

from . import shiprocket

logger = logging.getLogger(__name__)


class ReturnShippingError(Exception):
    """Base error for reverse-pickup provider failures."""


class NoPartnerAvailableError(ReturnShippingError):
    """No integrated partner supports this PIN code / reverse pickup."""


def money(value):
    """Return a two-decimal Decimal, never a float, for customer-facing money."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ReturnShippingError(f'Invalid return shipping amount: {value!r}') from exc
    if not amount.is_finite() or amount < 0:
        raise ReturnShippingError(f'Invalid return shipping amount: {value!r}')
    return amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def platform_charge():
    """Hidden service charge, added to every partner rate before display."""
    return money(getattr(settings, 'RETURN_PLATFORM_CHARGE', Decimal('20.00')))


def customer_price(actual_charge):
    return money(money(actual_charge) + platform_charge())


def declared_value(return_request):
    """Value of the returned goods, required by Shiprocket reverse serviceability."""
    total = Decimal('0')
    for line in return_request.items.select_related('order_item'):
        try:
            unit_price = money(line.order_item.price)
        except ReturnShippingError:
            unit_price = Decimal('0')
        total += unit_price * line.quantity
    return max(money(total), Decimal('1.00'))


def _phone_digits(value):
    digits = re.sub(r'\D', '', str(value or ''))
    if len(digits) > 10 and digits.startswith('91'):
        digits = digits[10:]
    digits = digits[-10:]
    if len(digits) != 10:
        raise ReturnShippingError('A valid 10-digit pickup phone number is required.')
    return digits


def _positive_decimal(value, default):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(str(default))
    return number if number.is_finite() and number > 0 else Decimal(str(default))


def build_return_package(return_request):
    """Compute parcel weight/dimensions from the items actually being returned."""
    items = list(
        return_request.items.select_related(
            'order_item__product', 'order_item__variant__product'
        )
    )
    if not items:
        raise ReturnShippingError('A return request must contain at least one item.')

    total_weight_g = Decimal('0')
    total_length_cm = Decimal('0')
    max_breadth_cm = Decimal('0')
    max_height_cm = Decimal('0')
    for line in items:
        item = line.order_item
        if line.quantity <= 0:
            raise ReturnShippingError('Return quantities must be positive.')
        product = item.variant.product if item.variant_id else item.product
        sku = (
            (item.variant.sku if item.variant_id else '')
            or item.sku
            or product.sku
            or str(product.pk)
        )
        weight_g = shiprocket.weight_in_grams(
            product.variant_meta_weight, sku, shiprocket.DEFAULT_PACKAGE_WEIGHT_G
        )
        length_cm = _positive_decimal(
            product.variant_meta_length, shiprocket.DEFAULT_PACKAGE_LENGTH_CM
        )
        breadth_cm = _positive_decimal(
            product.variant_meta_breadth, shiprocket.DEFAULT_PACKAGE_BREADTH_CM
        )
        height_cm = _positive_decimal(
            product.variant_meta_height, shiprocket.DEFAULT_PACKAGE_HEIGHT_CM
        )
        total_weight_g += weight_g * line.quantity
        total_length_cm += length_cm * line.quantity
        max_breadth_cm = max(max_breadth_cm, breadth_cm)
        max_height_cm = max(max_height_cm, height_cm)

    weight_kg = total_weight_g / Decimal('1000')
    volumetric_kg = (
        total_length_cm * max_breadth_cm * max_height_cm
        / shiprocket.VOLUMETRIC_DIVISOR
    )
    return {
        # Send the real dead weight. Shiprocket calculates applied weight from
        # these dimensions; inflating this field would charge the customer twice.
        'weight_kg': weight_kg,
        'volumetric_weight_kg': volumetric_kg,
        'chargeable_weight_kg': max(weight_kg, volumetric_kg),
        'length_cm': total_length_cm,
        'breadth_cm': max_breadth_cm,
        'height_cm': max_height_cm,
    }


def pickup_and_delivery_pins(return_request):
    """Customer doorstep = pickup PIN, original fulfilment store = destination."""
    pickup = str(return_request.pickup_pincode or '').strip()
    store = return_request.order.assigned_store
    delivery = str(getattr(store, 'pincode', '') or '').strip()
    if not store and hasattr(return_request.order, 'shiprocket_response'):
        try:
            saved = json.loads(return_request.order.shiprocket_response or '{}')
            delivery = str(saved.get('pickup_postcode') or '').strip()
        except (TypeError, ValueError):
            delivery = ''
    if not delivery:
        delivery = str(getattr(settings, 'SHIPROCKET_PICKUP_POSTCODE', '')).strip()
    if not pickup.isdigit() or len(pickup) != 6:
        raise ReturnShippingError('Customer pickup PIN code must be six digits.')
    if not delivery.isdigit() or len(delivery) != 6:
        raise ReturnShippingError(
            'A six-digit warehouse PIN code is required for reverse pickup rates.'
        )
    return pickup, delivery


@dataclass(frozen=True)
class ReturnQuote:
    provider: str
    provider_name: str
    courier_id: str
    courier_name: str
    actual_charge: Decimal
    estimated_days: Decimal | None
    raw: dict


class ReturnShippingProvider:
    """Interface every connected logistics partner implements."""

    code = ''
    display_name = ''

    def quote(self, return_request, package, pickup_pincode, delivery_pincode):
        raise NotImplementedError

    def book_pickup(self, return_request, quote):
        raise NotImplementedError

    def track(self, return_request):
        raise NotImplementedError


def _reverse_pickup_location(order):
    """Registered Shiprocket warehouse used as the reverse parcel destination."""
    store = order.assigned_store
    if store:
        location = (
            (store.shiprocket_pickup_location or '').strip()
            or (store.store_code or '').strip()
            or (store.store_id or '').strip()
        )
        if location:
            return location
    return str(
        getattr(settings, 'SHIPROCKET_REVERSE_PICKUP_LOCATION', '')
        or getattr(settings, 'SHIPROCKET_PICKUP_LOCATION', 'Home')
        or 'Home'
    ).strip()


def _warehouse_details(order, delivery_pincode):
    """Destination address for the reverse parcel (our warehouse, not the customer)."""
    store = order.assigned_store
    if store:
        name = (store.manager_name or 'Warehouse').strip()
        address = (store.address or '').strip()
        city = (store.city or '').strip()
        state = (store.state or '').strip()
        email = (store.email or '').strip() or order.user.email
        phone = store.contact_number or store.phone
    else:
        name = str(
            getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_NAME', 'Warehouse') or 'Warehouse'
        ).strip()
        address = str(
            getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_ADDRESS', '') or ''
        ).strip()
        city = str(getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_CITY', '') or '').strip()
        state = str(getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_STATE', '') or '').strip()
        email = str(
            getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_EMAIL', '') or ''
        ).strip() or order.user.email
        phone = str(
            getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_PHONE', '') or ''
        ).strip() or order.customer_mobile
    name_parts = name.split(maxsplit=1)
    country = str(
        getattr(settings, 'SHIPROCKET_REVERSE_WAREHOUSE_COUNTRY', 'India') or 'India'
    ).strip()
    return {
        'shipping_customer_name': name_parts[0],
        'shipping_last_name': name_parts[1] if len(name_parts) > 1 else '',
        'shipping_address': address[:250] or order.shipping_address[:250],
        'shipping_city': city or order.shipping_city,
        'shipping_state': state or order.shipping_state,
        'shipping_country': country,
        'shipping_pincode': str(delivery_pincode).strip(),
        'shipping_email': email,
        'shipping_phone': _phone_digits(phone),
    }


def _pickup_succeeded(response):
    """Shiprocket reports pickup success in several different response shapes."""
    if not isinstance(response, dict):
        return False
    for key in ('pickup_status', 'pickup_generated', 'status'):
        if key in response:
            value = str(response[key]).strip().lower()
            return value not in ('0', 'false', 'failed', 'error')
    message = str(response.get('message') or '').strip().lower()
    if re.search(r'duplicate|already in pickup queue', message):
        # A repeated pickup request means a pickup is already scheduled.
        return True
    if re.search(r'not|fail|invalid|error', message):
        return False
    return True


def _tracking_url(response):
    data = response.get('tracking_data', response) if isinstance(response, dict) else {}
    if isinstance(data, dict):
        return str(data.get('track_url') or data.get('tracking_url') or '').strip()
    return ''


class ShiprocketReturnProvider(ReturnShippingProvider):
    """Reverse pickup through Shiprocket's live serviceability + reverse APIs."""

    code = 'shiprocket'
    display_name = 'Shiprocket'

    def quote(self, return_request, package, pickup_pincode, delivery_pincode):
        params = {
            'pickup_postcode': pickup_pincode,
            'delivery_postcode': delivery_pincode,
            'weight': float(package['weight_kg']),
            'length': float(package['length_cm']),
            'breadth': float(package['breadth_cm']),
            'height': float(package['height_cm']),
            'cod': 0,  # return shipping is always prepaid
            # Shiprocket returns reverse-pickup-eligible couriers only when
            # is_return is set. declared_value is mandatory with is_return=1.
            'is_return': 1,
            'declared_value': float(declared_value(return_request)),
        }
        response = shiprocket._do_request(
            'GET', 'courier/serviceability/', params=params, timeout=20
        )
        data = response.get('data', response) if isinstance(response, dict) else {}
        options = data.get('available_courier_companies', []) if isinstance(data, dict) else []
        quotes = []
        for option in options:
            if not isinstance(option, dict):
                continue
            if not _supports_reverse_pickup(option):
                continue
            courier_id = str(option.get('courier_company_id') or '').strip()
            if not courier_id:
                continue
            try:
                rate = money(option.get('rate'))
            except ReturnShippingError:
                continue
            days_raw = None
            for key in ('estimated_delivery_days', 'delivery_days', 'etd'):
                if option.get(key):
                    days_raw = option.get(key)
                    break
            days = None
            if days_raw is not None:
                digits = ''.join(
                    ch for ch in str(days_raw) if ch.isdigit() or ch == '.'
                )
                if digits:
                    try:
                        days = Decimal(digits)
                    except InvalidOperation:
                        days = None
            quotes.append(ReturnQuote(
                provider=self.code,
                provider_name=self.display_name,
                courier_id=courier_id,
                courier_name=(
                    option.get('courier_name') or option.get('courier_company') or ''
                ),
                actual_charge=rate,
                estimated_days=days,
                raw=option,
            ))
        return quotes

    def book_pickup(self, return_request, quote):
        """Create a reverse order, AWB and pickup after paid confirmation."""
        order = return_request.order
        package = build_return_package(return_request)
        _, delivery_pincode = pickup_and_delivery_pins(return_request)

        name = (return_request.pickup_name or '').strip()
        if not name:
            name = (order.customer_name or '').strip() or order.user.get_full_name() or order.user.email
        name_parts = name.split(maxsplit=1)
        phone = return_request.pickup_phone or order.customer_mobile
        if not phone:
            try:
                phone = order.user.profile.phone
            except Exception:
                phone = ''
        items = []
        for line in return_request.items.select_related('order_item__product', 'order_item__variant'):
            item = line.order_item
            sku = item.sku or (item.variant.sku if item.variant else '') or item.product.sku
            item_data = {
                'name': (item.product.name or 'Return item')[:100],
                'sku': sku or f'{return_request.return_id}-{item.pk}',
                'units': line.quantity,
                'selling_price': float(item.price),
                'discount': 0,
            }
            if getattr(item.product, 'hsn_code', ''):
                item_data['hsn'] = item.product.hsn_code
            items.append(item_data)

        # Internal reference only — never a new customer-facing sales order.
        internal_order_id = f'{return_request.return_id}-R'
        address = return_request.pickup_address or order.shipping_address
        payload = {
            'order_id': internal_order_id,
            'order_date': return_request.created_at.strftime('%Y-%m-%d'),
            'pickup_location': _reverse_pickup_location(order),
            'pickup_customer_name': name_parts[0],
            'pickup_last_name': name_parts[1] if len(name_parts) > 1 else '',
            'pickup_address': address[:250],
            'pickup_city': return_request.pickup_city or order.shipping_city,
            'pickup_state': return_request.pickup_state or order.shipping_state,
            'pickup_country': order.shipping_country or 'India',
            'pickup_pincode': str(return_request.pickup_pincode or order.shipping_zipcode).strip(),
            'pickup_email': order.user.email,
            'pickup_phone': _phone_digits(phone),
            'pickup_isd_code': '91',
            'order_items': items,
            'payment_method': 'Prepaid',
            'total_discount': 0,
            'sub_total': float(declared_value(return_request)),
            'length': float(package['length_cm']),
            'breadth': float(package['breadth_cm']),
            'height': float(package['height_cm']),
            'weight': float(package['weight_kg']),
        }
        payload.update(_warehouse_details(order, delivery_pincode))
        pickup_location_id = str(
            getattr(settings, 'SHIPROCKET_REVERSE_PICKUP_LOCATION_ID', '') or ''
        ).strip()
        if pickup_location_id:
            payload['pickup_location_id'] = pickup_location_id

        responses = {}
        # Shiprocket's documented reverse-order endpoint. The forward
        # /orders/create/adhoc + /shipments/create/reverse flow is not supported.
        responses['create_return_order'] = shiprocket._do_request(
            'POST', 'orders/create/return', payload
        )
        create_response = responses['create_return_order']
        sr_order_id = str(create_response.get('order_id') or '').strip()
        if not sr_order_id:
            raise ReturnShippingError('Shiprocket did not return an order id for reverse pickup.')
        shipment_id = str(
            create_response.get('shipment_id')
            or (create_response.get('data') or {}).get('shipment_id')
            or ''
        ).strip()
        if not shipment_id:
            raise ReturnShippingError('Shiprocket did not return a reverse shipment id.')

        responses['assign_awb'] = shiprocket._do_request(
            'POST', 'courier/assign/awb', {
                'shipment_id': shipment_id,
                'courier_id': str(quote.courier_id),
                'is_return': 1,
            },
        )
        awb_data = responses['assign_awb']
        awb_payload = awb_data.get('response', awb_data)
        if isinstance(awb_payload, dict) and isinstance(awb_payload.get('data'), dict):
            awb_payload = awb_payload['data']
        if not isinstance(awb_payload, dict):
            awb_payload = {}
        awb = str(awb_payload.get('awb_code') or '').strip()
        if str(awb_data.get('awb_assign_status', 1)) in ('0', 'False', 'false'):
            awb = ''
        if not awb:
            raise ReturnShippingError(
                f'Shiprocket did not assign an AWB for reverse pickup {return_request.return_id}.'
            )

        responses['generate_pickup'] = shiprocket._do_request(
            'POST', 'courier/generate/pickup', {'shipment_id': [shipment_id]}
        )
        if not _pickup_succeeded(responses['generate_pickup']):
            raise ReturnShippingError(
                'Shiprocket did not confirm the reverse pickup schedule: '
                f'{responses["generate_pickup"]}'
            )
        tracking_response = None
        try:
            tracking_response = self._fetch_tracking(awb)
            responses['track'] = tracking_response
        except ReturnShippingError as exc:
            logger.warning('Initial reverse tracking fetch failed: %s', exc)

        return {
            'shiprocket_order_id': sr_order_id,
            'shipment_id': shipment_id,
            'awb': awb,
            'courier_id': str(quote.courier_id),
            'courier_name': (
                awb_payload.get('courier_name') or quote.courier_name
            ),
            'tracking_url': (
                awb_payload.get('tracking_url') or awb_payload.get('track_url')
                or _tracking_url(tracking_response)
            ),
            'pickup_status': 'scheduled',
            'tracking_status': _tracking_status(tracking_response),
            'responses': responses,
        }

    def track(self, return_request):
        if not return_request.reverse_awb:
            raise ReturnShippingError('No reverse AWB is available to track.')
        response = self._fetch_tracking(return_request.reverse_awb)
        return {
            'status': _tracking_status(response),
            'raw': response,
        }

    def _fetch_tracking(self, awb):
        return shiprocket._do_request(
            'GET', f'courier/track/awb/{url_quote(str(awb), safe="")}', timeout=15
        )


def _supports_reverse_pickup(option):
    """Respect explicit reverse-pickup flags when a partner supplies them."""
    for key in (
        'reverse_pickup', 'reverse_pickup_available', 'supports_reverse',
        'is_reverse_pickup_available',
    ):
        if key in option:
            value = option.get(key)
            return value in (True, 1, '1', 'true', 'True', 'yes')
    return True


def _tracking_status(response):
    if not isinstance(response, dict):
        return ''
    # Webhook payloads use a flat shape; the tracking API wraps everything in
    # tracking_data and keeps the human-readable status in shipment_track.
    candidates = [response]
    if isinstance(response.get('tracking_data'), dict):
        candidates.insert(0, response['tracking_data'])
    if isinstance(response.get('data'), dict):
        candidates.insert(0, response['data'])
    for candidate in candidates:
        track = candidate.get('shipment_track')
        if isinstance(track, list) and track and isinstance(track[0], dict):
            candidate = track[0]
        for key in ('current_status', 'shipment_status', 'status', 'current_status_description'):
            if candidate.get(key):
                return str(candidate[key])
    return ''


def get_providers():
    """Instantiate the currently connected delivery partners from settings."""
    paths = getattr(settings, 'RETURN_SHIPPING_PROVIDERS', [])
    providers = []
    for path in paths:
        try:
            provider = import_string(path)()
            if not getattr(provider, 'code', ''):
                raise ReturnShippingError(f'{path} has no provider code')
            providers.append(provider)
        except Exception as exc:  # a broken partner must not block the others
            logger.error('Could not load return shipping provider %s: %s', path, exc)
    return providers


def fetch_live_quotes(return_request):
    """Fetch live rates from every integrated partner; lowest first."""
    package = build_return_package(return_request)
    pickup_pincode, delivery_pincode = pickup_and_delivery_pins(return_request)
    quotes = []
    for provider in get_providers():
        try:
            quotes.extend(
                provider.quote(return_request, package, pickup_pincode, delivery_pincode)
            )
        except ReturnShippingError as exc:
            logger.warning('Return quote failed for %s: %s', provider.code, exc)
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            logger.warning('Return quote failed for %s: %s', provider.code, exc)
    quotes.sort(key=lambda q: (q.actual_charge, q.provider, q.courier_id))
    if not quotes:
        raise NoPartnerAvailableError(
            'No delivery partner currently supports reverse pickup for this PIN code.'
        )
    return quotes


def book_with_provider(return_request, provider_code, quote):
    for provider in get_providers():
        if provider.code == provider_code:
            return provider.book_pickup(return_request, quote)
    raise ReturnShippingError(f'Delivery partner {provider_code} is not connected.')


def track_with_provider(return_request, provider_code):
    for provider in get_providers():
        if provider.code == provider_code:
            return provider.track(return_request)
    raise ReturnShippingError(f'Delivery partner {provider_code} is not connected.')
