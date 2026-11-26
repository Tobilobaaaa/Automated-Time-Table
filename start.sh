#!/usr/bin/env bash
set -o errexit

if [ -n "${DATABASE_URL:-}" ]; then
  echo "Using DATABASE_URL (persistent database)."
else
  echo "WARNING: DATABASE_URL is not set. Using SQLite on the local disk. Data will disappear when this service restarts."
fi

python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py seed_sample_data
gunicorn timetable_project.wsgi:application --bind 0.0.0.0:${PORT:-8000}
