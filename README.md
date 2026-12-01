# WMS API

Django REST Framework backend for the 5x5 grid Warehouse Management System.

## Tech Stack

- Python 3.10–3.13
- Django 5.2, Django REST Framework, django-cors-headers
- SQLite (`SQLITE_PATH`, defaults to `./db.sqlite3`)
- Gunicorn for production serving

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Set the required environment variables (see `.env.example` for reference):

```bash
export SQLITE_PATH=./db.sqlite3
export EVAL_ADMIN_USERNAME=demo_admin
export EVAL_ADMIN_PASSWORD='<admin-password>'
export EVAL_AUDITOR_USERNAME=demo_auditor
export EVAL_AUDITOR_PASSWORD='<auditor-password>'
export EVAL_TECHNICIAN_USERNAME=demo_technician
export EVAL_TECHNICIAN_PASSWORD='<technician-password>'
```

Run migrations, seed the initial warehouse state, and start the dev server:

```bash
python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

Health check endpoint: `GET /health/` returns `200 {"status": "ok"}`.

## Environment Variables

- `WMS_HOSTED` — set to `1` in production to enforce `DEBUG=False`, HTTPS security headers, and strict host/secret checks.
- `DJANGO_SECRET_KEY` — cryptographic secret key (required when `WMS_HOSTED=1`).
- `DJANGO_ALLOWED_HOSTS` — comma-separated list of allowed hostnames (required when `WMS_HOSTED=1`).
- `CORS_ALLOWED_ORIGINS` — comma-separated list of allowed frontend origins.
- `SQLITE_PATH` — path to the SQLite database file (default: `./db.sqlite3`).
- `EVAL_ADMIN_USERNAME` / `EVAL_ADMIN_PASSWORD` — seeded Admin user.
- `EVAL_AUDITOR_USERNAME` / `EVAL_AUDITOR_PASSWORD` — seeded Auditor user.
- `EVAL_TECHNICIAN_USERNAME` / `EVAL_TECHNICIAN_PASSWORD` — seeded Technician user.

## Checks & Tests

```bash
pip install -r requirements-dev.txt
ruff check .
ruff format --check .
python manage.py makemigrations --check --dry-run
python manage.py test
```
