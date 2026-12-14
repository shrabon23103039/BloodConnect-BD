#!/bin/sh
set -eu

: "${PORT:?Render must provide PORT}"
if [ ! -f /app/staticfiles/staticfiles.json ]; then
  python manage.py collectstatic --noinput
fi
exec daphne -b 0.0.0.0 -p "${PORT}" config.asgi:application
