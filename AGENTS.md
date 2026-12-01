# AGENTS.md (`wms-api`)

Repository guide for human contributors and coding agents working on `wms-api`.

## Stack & Layout

- **Runtime & Stack:** Python `3.10`–`3.13`, `Django==5.2.19` LTS, `djangorestframework==3.18.3`, `django-cors-headers==4.9.0`, `ruff==0.17.6` (dev).
- **Directories & Files:**
  - `config/` — `settings.py`, `urls.py` (`/health/`, `/api/`), `exceptions.py` (`OperationalError` → `503 Retry-After: 1`, `IntegrityError` → `409`), `wsgi.py`, `asgi.py`.
  - `apps/users/` — Custom `User` model (`role`, `is_protected_demo`, `CustomUserManager`), role permissions, serializers, auth & user-admin views, tests.
  - `apps/warehouse/` — `StorageLocation`, `Pallet`, `StockMovement`, `Shuttle` models, transactional `services.py`, serializers, views, `management/commands/seed_demo.py`, tests.
  - `evaluation.json` — Local evaluation config (`ready_path: "/health/"`, `setup_commands: ["python manage.py seed_demo"]`).
  - `README.md`, `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `.env.example`.

## Local Commands

```bash
# Export required env vars first (.env is not auto-loaded by Django)
python manage.py migrate --noinput
python manage.py seed_demo          # requires EVAL_{ADMIN,AUDITOR,TECHNICIAN}_{USERNAME,PASSWORD}
python manage.py runserver 127.0.0.1:8000 --noreload

python manage.py test
python manage.py makemigrations --check --dry-run
ruff check .
ruff format --check .
```

## Non-Negotiable Invariants

- **Warehouse floor & DB constraints:** 5×5 grid (`A1`–`E5`). `A1` is the transient transfer point (`is_transfer_point=True`) and must always reject pallet Load/Unload with `400` (`code: "transfer_point_forbidden"`). Capacity is strictly `24`. Keep `Pallet.location` (`OneToOneField`, `on_delete=PROTECT`), the ghost-stock `CheckConstraint` (`IN_STOCK` ⇔ `location IS NOT NULL`), and conditional `UniqueConstraint`s on active (`IN_STOCK`) `pallet_number` and `barcode`.
- **SQLite path, concurrency & ABA safety:** `settings.py` must honor `SQLITE_PATH` (expanding `~` and auto-creating parent directories) and configure `DATABASES["default"]` with `timeout: 5` and `transaction_mode: "IMMEDIATE"` without WAL mode (safe on network filesystems). Keep mutations inside `transaction.atomic()`, cap quantities `[1, 1_000_000]`, and enforce `expected_pallet_id` matching in `unload_pallet` (`409` `code: "stale_occupant"` / `"location_empty"`).
- **Auth, RBAC & protected demo accounts:**
  - Keep DRF `TokenAuthentication` (`SessionAuthentication` intentionally disabled). `POST /api/auth/logout/` is client-discard only so shared `demo_*` sessions do not invalidate each other; password resets and user deactivations (`is_active=False`) must delete server tokens inside `transaction.atomic()`.
  - Admin user creation/role assignment allows only `auditor` and `technician`; block self-lockout, last-active-admin removal/demotion (`409`), and edits/removal of `is_protected_demo=True` accounts (`403`).
- **Idempotent seeding (`seed_demo`):** Read `EVAL_*` environment variables (without stripping whitespace from passwords). Running `seed_demo` repeatedly must preserve existing non-demo records and warehouse/history data while updating demo passwords/roles and deactivating stale `is_protected_demo` users if usernames rotate.
- **Dashboard 7-day history:** `compute_7_day_history` computes pre-window occupancy via SQL aggregate in `UTC`, replays `T-6..T-1` end-of-day movements, and sets `Today` to the live `IN_STOCK` count.
- **Hosted safety (`WMS_HOSTED=1`) & secrets:** Setting `WMS_HOSTED=1` must force `DEBUG=False`, require `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`, restrict DRF to `JSONRenderer`, set `NUM_PROXIES = 1` with `20/min` login throttling, and enable HTTPS/HSTS headers. Never commit `.env`, `*.sqlite3`, or real credentials.
