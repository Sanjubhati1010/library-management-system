#!/bin/sh
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

case "${RUN_SEED_DATA:-false}" in
    true|TRUE|1|yes|YES)
        echo "Seeding sample library data..."
        python manage.py seed_data
        ;;
esac

exec "$@"
