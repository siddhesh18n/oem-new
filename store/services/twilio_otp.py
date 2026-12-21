"""Twilio SMS delivery for login OTPs.

OTPs are still generated and validated by the application (see ``LoginOTP``);
Twilio is only used as the delivery channel. The helper deliberately never
raises, so a Twilio outage cannot break the email OTP login flow.
"""

import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TWILIO_API_BASE = 'https://api.twilio.com/2010-04-01'
TWILIO_TIMEOUT_SECONDS = 10
OTP_EXPIRY_MINUTES = 10

DEFAULT_SMS_BODY = (
    'Your login OTP is {otp}. It is valid for {minutes} minutes. '
    'Do not share this code with anyone.'
)


def normalize_phone_number(raw_phone, default_country_code=None):
    """Return an E.164 phone number (e.g. ``+919876543210``) or ``''``.

    Indian numbers are accepted in the common local formats (10 digits, a
    leading ``0``, or with the country code already present). A ``+`` prefix
    is always respected as an international number.
    """
    if raw_phone is None:
        return ''

    value = str(raw_phone).strip()
    if not value:
        return ''

    digits = re.sub(r'\D', '', value)
    if not digits:
        return ''

    if default_country_code is None:
        default_country_code = getattr(settings, 'TWILIO_DEFAULT_COUNTRY_CODE', '+91')
    country_digits = re.sub(r'\D', '', default_country_code or '')

    if value.startswith('+'):
        normalized = digits
    elif digits.startswith('00'):
        normalized = digits[2:]
    elif len(digits) == 10:
        normalized = f'{country_digits}{digits}'
    elif len(digits) == 11 and digits.startswith('0'):
        normalized = f'{country_digits}{digits[1:]}'
    elif country_digits and digits.startswith(country_digits) and len(digits) > 10:
        normalized = digits
    else:
        normalized = digits

    if not 8 <= len(normalized) <= 15:
        return ''
    return f'+{normalized}'


def mask_phone_number(raw_phone):
    """Return a display-safe version such as ``+91******3210``."""
    normalized = normalize_phone_number(raw_phone)
    if not normalized:
        return ''
    return f'{normalized[:3]}******{normalized[-4:]}'


def _credentials():
    """Return ``(account_sid, username, password)`` for Twilio auth.

    API key authentication is preferred when key credentials are configured;
    otherwise the account SID + auth token pair is used.
    """
    account_sid = (getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
    api_key_sid = (getattr(settings, 'TWILIO_API_KEY_SID', '') or '').strip()
    api_key_secret = (getattr(settings, 'TWILIO_API_KEY_SECRET', '') or '').strip()
    auth_token = (getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()

    if account_sid and api_key_sid and api_key_secret:
        return account_sid, api_key_sid, api_key_secret
    if account_sid and auth_token:
        return account_sid, account_sid, auth_token
    return '', '', ''


def is_sms_configured():
    """Return ``True`` when Twilio has everything needed to send an SMS."""
    account_sid, username, password = _credentials()
    sender = (
        (getattr(settings, 'TWILIO_MESSAGING_SERVICE_SID', '') or '').strip()
        or (getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip()
    )
    return bool(account_sid and username and password and sender)


def _build_body(otp):
    template = getattr(settings, 'TWILIO_OTP_MESSAGE', DEFAULT_SMS_BODY) or DEFAULT_SMS_BODY
    return template.format(otp=otp, minutes=OTP_EXPIRY_MINUTES)


def send_otp_sms(phone, otp):
    """Send ``otp`` to ``phone`` through Twilio.

    Returns a dict with ``sent`` (bool) plus ``to``, ``sid`` on success and
    ``reason`` on failure. Never raises.
    """
    to_number = normalize_phone_number(phone)
    if not to_number:
        return {'sent': False, 'reason': 'no-phone'}

    if not is_sms_configured():
        logger.warning(
            'Twilio SMS is not configured; skipping OTP SMS to %s',
            mask_phone_number(to_number),
        )
        return {'sent': False, 'reason': 'not-configured'}

    account_sid, username, password = _credentials()
    messaging_service_sid = (getattr(settings, 'TWILIO_MESSAGING_SERVICE_SID', '') or '').strip()
    from_number = (getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip()

    payload = {'To': to_number, 'Body': _build_body(otp)}
    if messaging_service_sid:
        payload['MessagingServiceSid'] = messaging_service_sid
    else:
        payload['From'] = from_number

    url = f'{TWILIO_API_BASE}/Accounts/{account_sid}/Messages.json'

    try:
        response = requests.post(
            url,
            data=payload,
            auth=(username, password),
            timeout=TWILIO_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.error(
            'Twilio OTP SMS to %s failed: %s',
            mask_phone_number(to_number),
            exc,
        )
        return {'sent': False, 'reason': 'network-error'}

    if response.status_code in (200, 201):
        message_sid = ''
        try:
            message_sid = response.json().get('sid', '')
        except ValueError:
            pass
        logger.info(
            'Twilio OTP SMS sent to %s (SID %s)',
            mask_phone_number(to_number),
            message_sid,
        )
        return {'sent': True, 'to': mask_phone_number(to_number), 'sid': message_sid}

    logger.error(
        'Twilio OTP SMS to %s failed with HTTP %s: %s',
        mask_phone_number(to_number),
        response.status_code,
        response.text[:500],
    )
    return {'sent': False, 'reason': f'http-{response.status_code}'}
