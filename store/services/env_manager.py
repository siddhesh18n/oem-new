"""Safe, targeted ``.env`` updates for the API Key Management feature.

Only explicitly provided variable names are touched. Every other line
(comments, blank lines, unrelated variables, inline comments) is preserved
byte-for-byte where possible, and writes are atomic via ``os.replace``.

Runtime changes are applied to ``os.environ`` and already-imported Django
settings in-process. Long-running workers should still be restarted during a
maintenance window for a full reload; no automatic server restart is attempted.
"""

import logging
import os
import re
import socket
import tempfile
from pathlib import Path

from django.conf import settings

from .credential_crypto import mask_secret

logger = logging.getLogger(__name__)

MANAGED_MARKER = '# Added by API Key Management'
KEY_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def env_path() -> Path:
    """Resolve the env file lazily so tests can override it."""
    configured = getattr(settings, 'API_KEYS_ENV_FILE', '')
    if configured:
        return Path(configured)
    return Path(getattr(settings, 'BASE_DIR', Path('.'))) / '.env'


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _split_inline_comment(value: str):
    """Separate a trailing ``# comment`` from an unquoted env value."""
    match = re.search(r'\s+#', value)
    if match:
        return value[:match.start()].rstrip(), value[match.start():]
    return value, ''


def _format_value(value) -> str:
    text = str(value)
    if not text:
        return '""'
    if text[0] in ('"', "'"):
        # Decouple strips a matching outer pair; avoid a leading quote.
        return '"' + text + '"' if "'" in text else "'" + text + "'"
    if any(ch.isspace() for ch in text) or '#' in text:
        return '"' + text + '"'
    return text


def read_env_variables(path: Path | None = None) -> dict:
    """Return ``{name: value}`` from the env file (internal use only)."""
    path = path or env_path()
    if not path.exists():
        return {}
    values = {}
    with path.open('r', encoding='utf-8', errors='replace') as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            if KEY_PATTERN.match(key):
                values[key] = _unquote(value)
    return values


def env_status(names) -> dict:
    """Metadata only: whether a variable is set and a masked preview.

    Never returns raw values to callers.
    """
    current = read_env_variables()
    result = {}
    for name in names:
        value = current.get(name, '')
        result[name] = {
            'configured': bool(value),
            'preview': mask_secret(value),
        }
    return result


def update_env_variables(mapping: dict) -> dict:
    """Update only the named variables and return what was newly appended.

    ``mapping`` keys are validated to be real env variable names. The update
    is atomic; a failure leaves the original file untouched.
    """
    mapping = {str(k): str(v) for k, v in (mapping or {}).items() if v is not None}
    for key in mapping:
        if not KEY_PATTERN.match(key):
            raise ValueError(f'Invalid environment variable name: {key!r}')

    path = env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.read_text(encoding='utf-8').splitlines(keepends=True) if path.exists() else []

    updated_lines = []
    seen = set()
    for raw in original:
        stripped = raw.strip()
        if stripped and not stripped.startswith('#') and '=' in stripped:
            key = stripped.split('=', 1)[0].strip()
            if key in mapping:
                old_value = _unquote(stripped.split('=', 1)[1].strip())
                _, comment = _split_inline_comment(old_value)
                newline = '\r\n' if raw.endswith('\r\n') else ('\n' if raw.endswith('\n') else '')
                updated_lines.append(f'{key}={_format_value(mapping[key])}{comment}{newline}')
                seen.add(key)
                continue
        updated_lines.append(raw)

    missing = [key for key in mapping if key not in seen]
    if missing:
        if updated_lines and not updated_lines[-1].endswith(('\n', '\r')):
            updated_lines[-1] += '\n'
        if updated_lines:
            updated_lines.append('\n')
        updated_lines.append(f'{MANAGED_MARKER}\n')
        for key in missing:
            updated_lines.append(f'{key}={_format_value(mapping[key])}\n')

    new_content = ''.join(updated_lines)

    # Verify unrelated variables are unchanged before committing the write.
    old_values = read_env_variables(path)
    new_values = {}
    for raw in new_content.splitlines():
        line = raw.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            new_values[k.strip()] = _unquote(v)
    for key, value in old_values.items():
        if key not in mapping and new_values.get(key) != value:
            raise RuntimeError(f'Refusing to write: unrelated variable {key} would change.')

    fd, temp_name = tempfile.mkstemp(prefix='.env-apikey-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as handle:
            handle.write(new_content)
            handle.flush()
            os.fsync(handle.fileno())
        _harden_file(Path(temp_name))
        os.replace(temp_name, path)
        _harden_file(path)
    except Exception:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise
    return {'appended': missing}


def _harden_file(path: Path) -> None:
    """Best-effort restriction of file permissions (POSIX)."""
    try:
        path.chmod(0o600)
    except (OSError, NotImplementedError):
        # Windows uses ACLs; the project is gitignored for .env files.
        pass


def delete_env_variables(names) -> dict:
    """Remove only explicitly named variables, preserving all other lines."""
    names = set(names or [])
    if not names:
        return {'removed': []}
    path = env_path()
    if not path.exists():
        return {'removed': []}
    original = path.read_text(encoding='utf-8').splitlines(keepends=True)
    kept = []
    removed = []
    for raw in original:
        stripped = raw.strip()
        if stripped and not stripped.startswith('#') and '=' in stripped:
            key = stripped.split('=', 1)[0].strip()
            if key in names:
                removed.append(key)
                continue
        kept.append(raw)
    new_content = ''.join(kept)
    fd, temp_name = tempfile.mkstemp(prefix='.env-apikey-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as handle:
            handle.write(new_content)
            handle.flush()
            os.fsync(handle.fileno())
        _harden_file(Path(temp_name))
        os.replace(temp_name, path)
        _harden_file(path)
    except Exception:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise
    return {'removed': removed}


def apply_runtime_config(values: dict) -> None:
    """Update in-memory settings/env for changed keys without a restart."""
    for key, value in (values or {}).items():
        os.environ[key] = str(value)
        if hasattr(settings, key):
            setattr(settings, key, str(value))
    # Invalidate cached tokens so updated Shiprocket credentials take effect.
    try:
        from .shiprocket import clear_token_cache
        clear_token_cache()
    except Exception:
        logger.debug('Shiprocket token cache was not available for clearing.', exc_info=True)


def validate_target_url(url: str, environment: str = 'development') -> str:
    """Reject unsafe test targets (SSRF guard). Returns the validated URL."""
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url or '')
    except ValueError:
        raise ValueError('Invalid endpoint URL.')
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('Endpoint must be an http(s) URL.')
    if parsed.username or parsed.password:
        raise ValueError('Endpoint must not contain embedded credentials.')
    host = parsed.hostname or ''
    if not host:
        raise ValueError('Endpoint host is missing.')
    if environment == 'production' and parsed.scheme != 'https' and host not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Production endpoints must use HTTPS.')

    import ipaddress
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == 'https' else 80))
            addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
        except (socket.gaierror, ValueError):
            raise ValueError('Endpoint host could not be resolved.')

    for addr in addresses:
        if addr.is_loopback and host in ('localhost', '127.0.0.1', '::1'):
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved:
            raise ValueError('Endpoint resolves to a disallowed (private) address.')
    return url
