#!/usr/bin/env bash
set -o errexit

pip install --upgrade pip
pip install -r requirements.txt

python manage.py collectstatic --noinput
python manage.py migrate --noinput

case "${RUN_SEED_DEMO:-false}" in
    true|TRUE|1|yes|YES|on|ON)
        echo "Running one-time demo seed (skipped automatically if catalog already exists)..."
        python manage.py seed_demo --if-empty
        ;;
esac
