# API Key Management (Admin Panel)

A centralized, additive API integration manager built with the project's existing
Django / DRF / Bootstrap stack. No new frontend framework or service was added.

## Where it lives in the UI

`Admin sidebar → Configuration → Settings → API Keys Management`

- Listing page: `/dashboard/settings/api-keys/`
- Details page: `/dashboard/settings/api-keys/<id>/`

Only global staff accounts can manage configurations. Store-scoped accounts are
blocked both by the view check and the existing `StoreDashboardAccessMiddleware`.
Showing/copying a raw credential additionally requires superuser status or the
`store.reveal_apikeyconfig` Django permission (assignable via Groups in `/admin/`).

## New files

| File | Purpose |
|---|---|
| `store/api_key_models.py` | `APIKeyConfig`, `APIKeyAuditLog`, provider/env constants |
| `store/services/credential_crypto.py` | Fernet field encryption, masking, `EncryptedTextField` |
| `store/services/env_manager.py` | Safe targeted `.env` reads/writes, runtime reload, SSRF guard |
| `store/api_key_services.py` | Validation, CRUD, audit, env sync, connection testing |
| `store/api_key_api.py` | DRF JSON endpoints |
| `store/api_key_views.py` | Server-rendered listing/detail pages |
| `store/migrations/0044_api_key_management.py` | Creates the two new tables |
| `store/management/commands/import_api_keys_from_env.py` | Idempotent importer from existing `.env` |
| `store/test_api_keys.py` | Tests covering auth, CRUD, masking, env safety, testing, env import |
| `store/test_abandoned_carts.py` | Regression tests for the fixed abandoned-carts page logic |
| `store/templates/store/admin_dashboard/api_keys.html` | Listing page + add/edit drawer + delete modal |
| `store/templates/store/admin_dashboard/api_key_detail.html` | Detail page (view/edit/test/delete/history) |
| `store/templates/store/admin_dashboard/api_key_form_fields.html` | Shared form fields |
| `store/templates/store/admin_dashboard/includes/abandoned_carts_card.html` | Reusable live-refresh fragment for the abandoned-carts table |
| `static/css/api_keys.css` | Admin-themed styles |
| `static/js/abandoned_carts.js` | Background polling and fragment swap for abandoned carts |
| `static/js/api_keys.js` | Drawer, masking, copy, save, status, test, delete interactions |
| `API_KEY_MANAGEMENT.md` | This document |

## Modified files

| File | Change |
|---|---|
| `store/models.py` | Imports the new models so Django registers them in the `store` app |
| `store/urls.py` | Adds page routes under `/dashboard/` and JSON routes under `/api/v1/admin/` |
| `store/templates/store/admin_dashboard/sidebar.html` | Adds **Settings → API Keys Management** |
| `watch_store/settings.py` | Adds optional `API_KEYS_ENCRYPTION_KEY` and `API_KEYS_ENV_FILE` |
| `requirements.txt` | Declares `cryptography>=42.0.0` (already installed in the venv) |
| `store/admin_dashboard_views.py` | Fixed abandoned carts: group by customer before pagination, safe `?page=` handling, cart-ID search, correct counts/totals/links |
| `store/templates/store/admin_dashboard/abandoned_carts.html` | Search ID, URL-encoded customer link, customer-based copy, removed duplicate action-menu JS |
| `store/templates/store/admin_dashboard/abandoned_cart_detail.html` | Consistent six-digit `CART-000000` display |
| `static/js/order_management.js` | Fixed three-dot menu toggle (click again to close) |

The API Key Management feature itself does not alter any existing model, view,
template block, or integration. The abandoned-carts changes above are the only
behavioral fixes to existing pages.

## Database migration

```bash
.\venv\Scripts\python.exe manage.py migrate
```

`0044_api_key_management` creates:

- `store_apikeyconfig` — name, provider, encrypted credentials, endpoint,
  environment, status, description, `.env` variable mapping, timestamps,
  creator/updater, last test result.
- `store_apikeyauditlog` — append-only action records with actor, IP, user agent,
  safe metadata, and timestamps. `config` is `SET_NULL`, so history survives deletion.

The migration is purely additive; it does not alter or drop any existing table.
It was already applied to the local `db.sqlite3` during implementation.

Credential columns use `EncryptedTextField` (Fernet) and store ciphertext only.
Decryption uses a key derived from `API_KEYS_ENCRYPTION_KEY`, falling back to
`SECRET_KEY`. Changing `API_KEYS_ENCRYPTION_KEY` later requires re-saving each
credential to re-encrypt it.

## Environment configuration

Existing `.env` values are never rendered into the page. Importing reads the
known provider variables and stores encrypted copies in the database without
editing `.env`; saving a configuration rewrites only that configuration's mapped
lines. Each configuration has a mapping to env variable names; provider defaults
are prefilled (e.g. Cashfree → `CASHFREE_APP_ID`, `CASHFREE_SECRET_KEY`,
`CASHFREE_API_URL`).

When a mapped value is saved, the backend:

1. Encrypts it into the database.
2. Rewrites only the mapped lines in `.env` atomically (temp file + `os.replace`),
   preserving comments, order and unrelated variables.
3. Updates `os.environ` and already-imported Django settings in-process, and
   clears the cached Shiprocket token.
4. Records an audit entry and reports success/warnings in the UI.

Optional settings (add to `.env` only if needed):

```dotenv
# Separate key for credential encryption (recommended in production).
API_KEYS_ENCRYPTION_KEY=<long-random-secret>
# Absolute path to the .env file to manage; defaults to <project>/.env
API_KEYS_ENV_FILE=
```

Long-running workers should still be restarted during a maintenance window for
a complete reload; the panel never restarts the web server itself.

To import credentials that already exist in `.env` into encrypted records:

```bash
.\venv\Scripts\python.exe manage.py import_api_keys_from_env
```

It is additive and idempotent: existing configurations are skipped, no values
are printed, and unrelated variables are left untouched.

The API Keys page also performs this import automatically on first load when the
list is empty and no previous import or deletion has been recorded. That
bootstrap makes already-configured integrations (Cashfree, Shiprocket, Twilio,
Groq AI and SMTP / Email) visible immediately after upgrading, while still not
repopulating a list that an administrator deliberately emptied. Afterwards, use
the **Import from .env** button on the listing page or the JSON endpoint below
to rescan; existing rows are never overwritten.

## API endpoints

JSON API base: `/api/v1/admin/api-keys/`  
Authentication: Django session (CSRF token required from the browser). All
endpoints require an authenticated global staff account; ordinary customers get
`403`, and store-scoped accounts are blocked by middleware.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/admin/api-keys/` | List configurations (masked secrets only) |
| POST | `/api/v1/admin/api-keys/` | Create configuration |
| GET | `/api/v1/admin/api-keys/<id>/` | Detail (masked secrets only) |
| PUT/PATCH | `/api/v1/admin/api-keys/<id>/` | Update configuration |
| DELETE | `/api/v1/admin/api-keys/<id>/?purge_env=true` | Delete; `purge_env` is optional |
| PATCH | `/api/v1/admin/api-keys/<id>/status/` | Activate/deactivate (`{"is_active": true|false}`) |
| POST | `/api/v1/admin/api-keys/<id>/test/` | Server-side connection test |
| POST | `/api/v1/admin/api-keys/<id>/reveal/` | Reveal/copy one credential (permission-gated) |
| GET | `/api/v1/admin/api-keys/<id>/audit/` | Last 50 audit records |
| GET | `/api/v1/admin/api-keys/env/` | Env variable names + configured/masked status (no values) |
| POST | `/api/v1/admin/api-keys/import-env/` | Import existing `.env` credentials into encrypted records (idempotent) |

Create/update payload:

```json
{
  "name": "Primary Payments",
  "provider": "cashfree",
  "api_key": "app-id",
  "api_secret": "secret",
  "api_url": "https://sandbox.cashfree.com/pg",
  "client_id": "",
  "client_secret": "",
  "environment": "development",
  "is_active": true,
  "description": "Live checkout",
  "env_sync_enabled": true,
  "env_api_key": "CASHFREE_APP_ID",
  "env_api_secret": "CASHFREE_SECRET_KEY",
  "env_api_url": "CASHFREE_API_URL"
}
```

On update, an empty credential field means "keep the saved credential".
Validation errors return HTTP `400` with an `errors` object keyed by field name.
Successful responses never include raw credential values — only masked previews
and `configured` booleans.

Reveal payload:

```json
{"field": "api_secret", "purpose": "copy"}
```

Allowed `field` values: `api_key`, `api_secret`, `client_id`, `client_secret`.
`purpose=copy` records a `copied` audit action; otherwise `revealed`.

## How to use the panel

- **Add:** open **Add New API Key**, fill the fields, choose the environment and
  status, leave env mappings at their provider defaults unless you need custom
  names, then **Save API Key**.
- **Import existing integrations:** click **Import from .env** on the listing
  page and reload. Known providers already configured in `.env` appear as
  encrypted records; the response contains only integration names, never values.
  Existing records are skipped.
- **View:** click a name to open the details page. Credentials are masked; click
  the eye icon to show/hide (authorized admins only). Copy uses the clipboard and
  is logged.
- **Update:** change fields on the details page or the table's edit drawer and
  save. Leave credential inputs blank to keep them. Use the status button to
  activate/deactivate instantly.
- **Test:** open a configuration and click **Test Connection**. The backend
  validates credentials without exposing them, checks for SSRF unsafe endpoints,
  and displays a success or failure reason. Results are sanitized before display.
- **Delete:** use the trash icon/button, confirm in the modal, and optionally
  check "remove credentials from `.env`" to purge only that configuration's
  mapped variables. A 30-entry audit history appears on the detail page.

Supported test strategies: Cashfree, Shiprocket, Twilio, Groq, SMTP (`host:port`
in the endpoint field) and a generic custom HTTPS request.

## Abandoned carts page fixes

`/dashboard/abandoned-carts/` now groups rows by customer **before** pagination,
so the displayed count, item totals, page links and detail link all match the
same customer group. Search accepts a customer's name/email/phone/product as
before, plus a cart ID such as `12` or `CART-000012`. An invalid `?page=` value
(e.g. `?page=abc`) falls back to page 1 instead of raising a 500. The detail page
shows every cart for that customer with consistent six-digit IDs. The duplicate
inline three-dot handler was removed; the shared `order_management.js` handler
now toggles the menu closed on a second click and is event-delegated so it keeps
working after a table refresh.

The page is now live: `static/js/abandoned_carts.js` polls
`GET /dashboard/abandoned-carts/refresh/` every 30 seconds (paused while the tab
is hidden or the admin is typing/using a row menu). That endpoint re-runs the
server-side abandonment detection and returns only the table fragment as JSON;
the page swaps that fragment in without losing the search query or current page.
Both the full page and the refresh endpoint send `Cache-Control: no-store`, so a
browser can no longer serve a stale abandoned-carts view.

## Security notes

- Secrets are Fernet-encrypted at rest and decrypted only in memory.
- List/detail API responses, HTML and audit records contain masks only.
- Show/copy requires `is_superuser` or `store.reveal_apikeyconfig`.
- Connection errors are sanitized against every configured secret before being
  shown or stored; endpoint targets are validated against private/link-local
  addresses (SSRF protection) and production requires HTTPS.
- Every create/update/status/delete/reveal/copy/test/env action is audited with
  actor, IP and user agent. Audit details record field names, never values.
- No credential is written to `localStorage`, `sessionStorage`, logs, or URLs.
