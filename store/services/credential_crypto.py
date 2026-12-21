"""Authenticated encryption for API credentials stored in the database.

The master key is derived from ``API_KEYS_ENCRYPTION_KEY`` when configured,
otherwise from Django's ``SECRET_KEY``.  Rotating the dedicated setting allows
re-encryption without changing the Django signing key.

IMPORTANT: plaintext credentials must never be logged, serialized into API
responses, or rendered into templates.  Use :func:`mask_secret` for display.
"""

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models

logger = logging.getLogger(__name__)


def _fernet() -> Fernet:
    master = getattr(settings, 'API_KEYS_ENCRYPTION_KEY', '') or settings.SECRET_KEY
    digest = hashlib.sha256(str(master).encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value) -> str:
    """Encrypt a plaintext credential. Empty values stay empty."""
    if value is None or value == '':
        return ''
    return _fernet().encrypt(str(value).encode('utf-8')).decode('ascii')


def decrypt(token) -> str:
    """Decrypt a stored credential. Never raises; failures return empty string."""
    if not token:
        return ''
    try:
        return _fernet().decrypt(token.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        # Do not include the token (or plaintext) in the log message.
        logger.error('Could not decrypt an API credential; treating it as unset.')
        return ''


def mask_secret(value) -> str:
    """Return a short, non-reversible-looking display mask for a secret."""
    if not value:
        return ''
    text = str(value)
    if len(text) <= 4:
        return '\u2022' * len(text)
    if len(text) <= 8:
        return text[:2] + '\u2022' * (len(text) - 2)
    return f'{text[:3]}\u2022\u2022\u2022\u2022{text[-2:]}'


class EncryptedTextField(models.TextField):
    """Text field whose database value is Fernet-encrypted at rest.

    Plaintext lives only on the in-memory model instance. Lookups/filtering on
    this field are intentionally unsupported (ciphertext is randomised).
    """

    def from_db_value(self, value, expression, connection):
        return decrypt(value)

    def to_python(self, value):
        return value if value is not None else ''

    def get_prep_value(self, value):
        if value is None:
            return None
        return encrypt(value)

    def value_to_string(self, obj):
        # Serializers must not leak secrets even if a model is serialized.
        return ''
