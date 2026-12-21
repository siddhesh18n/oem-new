#!/bin/sh
set -e

# Prep work only when starting the web server, so one-off commands such as
# `docker compose run --rm web python manage.py shell` start instantly.
if [ "$1" = "gunicorn" ]; then
  if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
    echo ">> Applying database migrations"
    python manage.py migrate --noinput
  fi
  echo ">> Collecting static files"
  python manage.py collectstatic --noinput
fi

exec "$@"
