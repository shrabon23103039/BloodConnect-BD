#!/bin/sh
set -eu

: "${PORT:?Render must provide PORT}"
if [ ! -f /app/staticfiles/staticfiles.json ]; then
  python manage.py collectstatic --noinput
fi
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}"
