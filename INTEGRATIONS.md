# Integrations Management (Admin Panel)

A centralized Integrations dashboard and per-provider configuration system built
with the project's existing Django / DRF / Bootstrap admin stack. It reuses the
API Key Management module's Fernet encryption, `.env` adapter, audit log and
global-admin checks; no existing provider service was replaced.

> The written specification was used as the visual reference because no
> screenshot file was available in the workspace. The layout is a clean white,
> category-grouped card grid with green verification highlighting.

## UI locations

- Sidebar: **Configuration → Settings → General Settings / Integrations / API Keys Management**
- Dashboard list: `/dashboard/settings/integrations/`
- Detail page: `/dashboard/settings/integrations/<slug>/`
- Alias pages (matching the requested URLs): `/admin/settings/integrations/` and
  `/admin/settings/integrations/<slug>/`

The initial catalogue contains 35 integrations across Sales Channels,
ERP & Inventory, Couriers & Shipping, Payments and SMS & Communication. Additional
integrations can be created from the **Add Integration** drawer on the list page.

## Files

| File | Purpose |
|---|---|
| `store/integration_models.py` | `Integration`, `IntegrationConfiguration`, `IntegrationConnectionLog` |
| `store/integration_catalog.py` | Provider definitions: fields, env variable names, default URLs, test strategy |
| `store/integration_services.py` | Seeding, masking, validation, CRUD, credentials, env sync, audit, connection tests |
| `store/integration_api.py` | DRF JSON endpoints |
| `store/integration_views.py` | Server-rendered admin pages |
| `store/migrations/0045_integration_management.py` | Additive migration for the three tables |
| `store/templates/store/admin_dashboard/integrations.html` | Category-wise card dashboard + Add drawer |
| `store/templates/store/admin_dashboard/integration_detail.html` | Per-integration configuration page |
| `store/templates/store/admin_dashboard/general_settings.html` | Settings hub page |
| `static/css/integrations.css` | Dashboard/detail styling |
| `static/js/integrations.js` | Search, add drawer, `.env` detection/import |
| `static/js/integration_detail.js` | Save, show/copy, test, status, delete interactions |
| `store/test_integrations.py` | 10 tests covering security, CRUD, env safety and test results |

Modified existing files: `store/models.py` (registers new models), `store/urls.py`
(routes), `watch_store/urls.py` (`/admin/...` aliases), `watch_store/settings.py`
(env-overridable SMTP settings + sensitive-endpoint throttle),
`store/api_key_services.py` (audit detail whitelist), and the admin sidebar.

## Security model

- Credential values are encrypted at rest with `EncryptedTextField` (Fernet).
  The encryption key is `API_KEYS_ENCRYPTION_KEY`, falling back to `SECRET_KEY`.
- Normal API responses and HTML pages contain only masked previews and
  `configured` booleans. Raw values are returned only by the permission-gated
  reveal/copy endpoint.
- Reveal/copy requires a superuser or `store.reveal_integrationconfig` /
  `store.reveal_apikeyconfig`, and writes an audit entry.
- All endpoints require an authenticated global staff user; store-scoped users
  are blocked by the existing `StoreDashboardAccessMiddleware`.
- Unsafe methods use DRF `SessionAuthentication`, so browser requests require
  the CSRF token. Test and reveal endpoints use the `integration_sensitive`
  throttle (`10/minute`).
- Connectors call provider APIs from the server only. Test targets are validated
  against private/loopback ranges (SSRF guard) and messages are sanitized before
  being stored or displayed.

## `.env` compatibility adapter

- **Detect from .env** lists only variable names and masked previews. Raw values
  never leave the backend.
- **Import into encrypted storage** copies detected values into encrypted DB rows
  without editing `.env`. It is idempotent and never overwrites existing rows.
- Saving credentials rewrites only the mapped variables in `.env` atomically,
  preserving comments, order and unrelated variables. It then updates
  `os.environ` and already-imported Django settings in-process, and clears the
  Shiprocket token cache so existing services use the new credentials without a
  restart in the current process. Long-running workers should still be restarted
  during a maintenance window for a complete reload.
- Deleting credentials can optionally purge only the mapped `.env` variables.
- Existing Shiprocket, Cashfree, Twilio, SMTP and other settings-based services
  continue to read from Django settings; the adapter keeps those settings in
  sync with the admin-managed values.

## Connection status

A card is green with a checkmark **only** when all required fields are present,
the integration is active, and the most recent backend test succeeded. Other
states are neutral (`Not Configured`, `Not Tested`) or explicit failures
(`Authentication Failed`, `Invalid API Key`, `API Server Not Responding`,
`Configuration Missing`). Saving credentials never marks an integration connected.

Test strategies: Shiprocket login/token, Cashfree PG v2 orders, Twilio account
lookup, SMTP login, Shopify shop lookup, and a generic authenticated GET for all
other providers. Results are stored in `IntegrationConnectionLog` with timestamp
and user.

STPL SMS requires an API Key, API username, password and Sender Header before a
connection test can run. The test validates SmartPing username/password
authentication; the API Key is retained as a required STPL integration setting.

## API endpoints

Base: `/api/admin/integrations/` (also mirrored under `/api/v1/admin/integrations/`)

| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/` | List (masked) / add integration |
| GET, PUT, PATCH, DELETE | `/<id>/` | Detail / edit / delete |
| GET, POST, PUT, DELETE | `/<id>/credentials/` | View / save / delete credentials |
| POST | `/<id>/credentials/reveal/` | Authorized reveal/copy |
| PATCH, POST | `/<id>/status/` | Activate/deactivate |
| POST | `/<id>/test-connection/` | Live provider verification |
| GET | `/<id>/logs/` | Test history |
| GET | `/env/` | Env variable names + masked status |
| POST | `/import-env/` | Import detected `.env` values |

## Verification

```bash
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py test
```

The full suite (168 tests) passed after this module was added.
