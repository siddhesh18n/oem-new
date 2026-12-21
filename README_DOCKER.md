# Watch Store – Docker three-tier deployment

```
 Browser ──80/8080──▶ [ Tier 1: nginx ] ──▶ [ Tier 2: Django + Gunicorn ] ──▶ [ Tier 3: PostgreSQL ]
                        serves /static/        business logic, admin,           data (named volume)
                        serves /media/         Cashfree / Shiprocket / Twilio
                        reverse-proxy          (frontend + backend networks)    (backend network only)
```

Only nginx publishes a port. The database sits on an `internal` network that only the app container can reach.

## What changed vs. your original project

| File | Change |
|---|---|
| `Dockerfile`, `docker-entrypoint.sh` | NEW – app image (Python 3.12, non-root, Gunicorn). Entry point runs `migrate` + `collectstatic` before starting. |
| `nginx/Dockerfile`, `nginx/default.conf` | NEW – web tier: static, media, proxy, 50 MB upload limit. |
| `docker-compose.yml` | NEW – wires the three tiers, two networks, volumes, healthchecks. |
| `config/.env.example` | NEW – all settings in one file (copy to `config/.env`). |
| `.dockerignore` | NEW |
| `requirements.txt` | + `gunicorn`, `psycopg[binary]` |
| `watch_store/settings.py` | PostgreSQL when `DB_HOST` is set (SQLite otherwise, so local dev still works); `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, proxy-HTTPS header, secure cookies and CORS now come from env; refuses to start with `DEBUG=False` and the default secret key. |
| `store/signals.py` | Skip auto-created profile/variant when `raw=True` (fixture loading). Without this, importing your SQLite data would hit duplicate-profile errors. |
| `store/import_utils.py` | SQLite `PRAGMA` calls only run on SQLite. |
| `store/services/admin_reporting.py` + `management/commands/create_report_role.py` | The admin AI "SQL report" feature was hard-wired to SQLite and refused to run on anything else. Added a PostgreSQL path that runs the query read-only, with a timeout, as a restricted role that only has `SELECT` on the same column allow-list. It stays disabled on Postgres until that role exists. |

## Steps

**0. Prerequisites** – Docker Engine 24+ (or Docker Desktop) with Compose v2: `docker compose version`.

**1. Unzip and enter the project folder.**

**2. Create your config**
```bash
cp config/.env.example config/.env      # PowerShell: Copy-Item config\.env.example config\.env
```
Edit `config/.env`:
- `SECRET_KEY` – **use the same value as your current `.env`** if you are moving existing data (stored API credentials are encrypted with it). For a fresh site generate one:
  `python -c "import secrets; print(secrets.token_urlsafe(50))"`
- `POSTGRES_PASSWORD` – pick a strong one.
- `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` – your domain(s); for local testing keep `localhost` and `http://localhost:8080`.
- Copy your Cashfree / Shiprocket / Twilio / email / Groq values from the old `.env`.

**3. (Linux only) make the mounted folders writable by the container user (uid 1000)**
```bash
sudo chown -R 1000:1000 media config
chmod 666 db.sqlite3        # only needed for step 6A
```

**4. Build and start the database**
```bash
docker compose build
docker compose up -d db
```

**5. Create the tables**
```bash
docker compose run --rm web python manage.py migrate
```

**6A. Keep your existing data (SQLite → PostgreSQL)**
```bash
# export from the old SQLite file (DB_HOST= forces SQLite for this one command)
docker compose run --rm --no-deps -e DB_HOST= -v "${PWD}/db.sqlite3:/app/db.sqlite3" web \
  python manage.py dumpdata --natural-foreign --natural-primary \
  -e contenttypes -e auth.permission -e admin.logentry -e sessions \
  --indent 2 --output /app/config/data.json

# import into PostgreSQL
docker compose run --rm web python manage.py loaddata /app/config/data.json

# the dump contains customer data – remove it
rm config/data.json
```
Media files in `./media` are used as they are (they are bind-mounted).

**6B. Fresh start instead**
```bash
docker compose run --rm web python manage.py createsuperuser
```

**7. Start everything**
```bash
docker compose up -d
docker compose ps          # all three should be running / healthy
```
Open **http://localhost:8080** (store) and **http://localhost:8080/admin/**. Use another port with `HTTP_PORT=80 docker compose up -d`.

**8. (Optional) enable admin AI SQL reports on PostgreSQL**
```bash
docker compose exec web python manage.py create_report_role
```
`REPORT_DB_ROLE=report_reader` is already in `config/.env.example`; restart the app if you add it later (`docker compose restart web`).

**9. Check it works**
- Home page loads with CSS/JS and product images (nginx serving static + media).
- Log in to `/admin/` and the dashboard; open a product list and compare the counts with the old site.
- Upload an image in the admin and confirm it appears (media volume is writable).
- Place a test order if your payment keys are set.

## Everyday commands
```bash
docker compose logs -f web            # app logs (nginx, db likewise)
docker compose restart web            # after changing API keys in the admin panel
docker compose up -d --build          # after code changes
docker compose down                   # stop (data kept); add -v to ALSO delete the DB volume
docker compose exec web python manage.py shell
# backup / restore the database
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup.sql
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"' < backup.sql
```

## Before going to production
- Put TLS in front (Caddy / Traefik / cloud load balancer, or add certificates to nginx), then set `USE_X_FORWARDED_PROTO=True`, `SECURE_COOKIES=True`, `CSRF_TRUSTED_ORIGINS=https://your-domain`, and `CASHFREE_CALLBACK_BASE_URL=https://your-domain`.
- Keep `DEBUG=False`, `CORS_ALLOW_ALL_ORIGINS=False`.
- Back up the `postgres_data` volume and `./media` regularly.
- The db container receives every variable in `config/.env` (it only needs the three `POSTGRES_*`). If that bothers you, split the Postgres values into their own file.
- Gunicorn runs several workers; the admin API-key panel updates the running process of only one of them, so run `docker compose restart web` after changing keys.

## Troubleshooting
| Symptom | Fix |
|---|---|
| 403 CSRF failed on login | `CSRF_TRUSTED_ORIGINS` must contain the exact origin you browse to, scheme and port included. |
| 400 Bad Request / DisallowedHost | Add the host to `ALLOWED_HOSTS`. |
| Unstyled pages, `/static/` 404 | `docker compose logs web` – collectstatic must finish; then `docker compose restart nginx`. |
| `Permission denied` on uploads or when saving keys in admin | `sudo chown -R 1000:1000 media config` |
| 502 from nginx | `docker compose logs web` (usually a settings/DB error). |
| `attempt to write a readonly database` during export | `chmod 666 db.sqlite3` |
| loaddata unique-constraint error | A migration seeded a row that clashes with the dump; note the model named in the error and fix/remove that row in `data.json`. |

> **Update:** a Caddy container now sits in front of nginx and owns ports 80/443 (automatic HTTPS when a domain is set). nginx adds rate limits. For the fully automated AWS deployment see the Terraform bundle.
