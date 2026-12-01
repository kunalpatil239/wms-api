import os
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from apps.users.models import User
from apps.warehouse.models import Pallet, Shuttle, StockMovement, StorageLocation

COLUMNS = ("A", "B", "C", "D", "E")
ROWS = (1, 2, 3, 4, 5)

# Deterministic seed timeline anchored relative to today in UTC.
# Day offsets are relative to 00:00 UTC today.
# Pre-T-6 (-8 days): 8 initial LOADs so T-6 does not start from an empty warehouse.
# Daily EOD occupancy: T-6: 9, T-5: 11, T-4: 10, T-3: 13, T-2: 12, T-1: 10 (10 active).
SEED_EVENTS: tuple[tuple[str, int, int, str, str, str, str, int], ...] = (
    # Pre-T-6 baseline (8 loads -> occupancy = 8)
    ("LOAD", -8, 9, "PLT-1001", "BC-9001001", "Widget Alpha", "A2", 24),
    ("LOAD", -8, 10, "PLT-1002", "BC-9001002", "Servo Motor S4", "A3", 12),
    ("LOAD", -8, 11, "PLT-1003", "BC-9001003", "Copper Coil Pack", "B1", 40),
    ("LOAD", -8, 12, "PLT-1004", "BC-9001004", "Optical Sensor Kit", "B2", 18),
    ("LOAD", -8, 13, "PLT-1005", "BC-9001005", "Steel Bracket M8", "C1", 60),
    ("LOAD", -8, 14, "PLT-1006", "BC-9001006", "Gearbox Unit G2", "C3", 6),
    ("LOAD", -8, 15, "PLT-1007", "BC-9001007", "Hydraulic Valve", "D2", 15),
    ("LOAD", -8, 16, "PLT-1008", "BC-9001008", "Control PCB RevC", "E1", 32),
    # T-6: +1 -> 9
    ("LOAD", -6, 14, "PLT-1009", "BC-9001009", "Stepper Driver X", "D4", 20),
    # T-5: +2 -> 11
    ("LOAD", -5, 10, "PLT-1010", "BC-9001010", "Aluminum Rail 2m", "B4", 10),
    ("LOAD", -5, 15, "PLT-1011", "BC-9001011", "Power Supply 24V", "E2", 14),
    # T-4: -1 -> 10
    ("UNLOAD", -4, 11, "PLT-1005", "BC-9001005", "Steel Bracket M8", "C1", 60),
    # T-3: +3 -> 13
    ("LOAD", -3, 9, "PLT-1012", "BC-9001012", "Linear Bearing 16mm", "C5", 50),
    ("LOAD", -3, 13, "PLT-1013", "BC-9001013", "Relay Module 8Ch", "D1", 25),
    ("LOAD", -3, 16, "PLT-1014", "BC-9001014", "Cable Harness 5m", "E4", 30),
    # T-2: -2 +1 -> 12
    ("UNLOAD", -2, 10, "PLT-1007", "BC-9001007", "Hydraulic Valve", "D2", 15),
    ("UNLOAD", -2, 14, "PLT-1014", "BC-9001014", "Cable Harness 5m", "E4", 30),
    ("LOAD", -2, 17, "PLT-1015", "BC-9001015", "Safety Light Curtain", "B5", 8),
    # T-1: -2 -> 10 active pallets (A2, A3, B1, B2, B4, B5, C3, C5, D1, D4, E1, E2 minus 2 = 10)
    ("UNLOAD", -1, 11, "PLT-1008", "BC-9001008", "Control PCB RevC", "E1", 32),
    ("UNLOAD", -1, 15, "PLT-1015", "BC-9001015", "Safety Light Curtain", "B5", 8),
)


def _require_env(name: str, *, strip: bool = True) -> str:
    raw = os.environ.get(name, "")
    value = raw.strip() if strip else raw
    if not value.strip():
        raise CommandError(f"Required environment variable {name} is missing or empty.")
    return value


class Command(BaseCommand):
    help = "Idempotently seed demo accounts, 5x5 warehouse grid, shuttle, and sample history."

    def handle(self, *args: object, **options: object) -> None:
        accounts = [
            (
                User.Role.ADMIN,
                _require_env("EVAL_ADMIN_USERNAME"),
                _require_env("EVAL_ADMIN_PASSWORD", strip=False),
            ),
            (
                User.Role.AUDITOR,
                _require_env("EVAL_AUDITOR_USERNAME"),
                _require_env("EVAL_AUDITOR_PASSWORD", strip=False),
            ),
            (
                User.Role.TECHNICIAN,
                _require_env("EVAL_TECHNICIAN_USERNAME"),
                _require_env("EVAL_TECHNICIAN_PASSWORD", strip=False),
            ),
        ]

        usernames = [username for _, username, _ in accounts]
        if len(set(usernames)) != 3:
            raise CommandError(
                "EVAL_* usernames for admin, auditor, and technician must be distinct."
            )

        with transaction.atomic():
            seeded_users: dict[str, User] = {}
            for role, username, password in accounts:
                user, created = User.objects.get_or_create(
                    username=username,
                    defaults={
                        "role": role,
                        "is_active": True,
                        "is_protected_demo": True,
                        "is_staff": role == User.Role.ADMIN,
                    },
                )
                changed = False
                invalidate_tokens = False
                if user.role != role:
                    user.role = role
                    changed = True
                    invalidate_tokens = True
                if not user.is_active:
                    user.is_active = True
                    changed = True
                if not user.is_protected_demo:
                    user.is_protected_demo = True
                    changed = True
                expected_staff = role == User.Role.ADMIN
                if user.is_staff != expected_staff:
                    user.is_staff = expected_staff
                    changed = True
                if created or not user.check_password(password):
                    user.set_password(password)
                    changed = True
                    invalidate_tokens = True
                if invalidate_tokens:
                    Token.objects.filter(user=user).delete()
                if changed:
                    user.save()
                seeded_users[role] = user

            stale_demo_users = User.objects.filter(is_protected_demo=True).exclude(
                username__in=usernames
            )
            for stale_user in stale_demo_users:
                stale_user.is_active = False
                stale_user.is_protected_demo = False
                stale_user.save(update_fields=["is_active", "is_protected_demo"])
                Token.objects.filter(user=stale_user).delete()

            locations: dict[str, StorageLocation] = {}
            for row in ROWS:
                for col in COLUMNS:
                    code = f"{col}{row}"
                    is_transfer = code == "A1"
                    loc, _ = StorageLocation.objects.update_or_create(
                        code=code,
                        defaults={
                            "column": col,
                            "row": row,
                            "is_transfer_point": is_transfer,
                        },
                    )
                    locations[code] = loc

            Shuttle.objects.get_or_create(
                identifier="SHUTTLE-01",
                defaults={"status": "IDLE", "battery_percentage": 88},
            )

            if StockMovement.objects.count() == 0 and Pallet.objects.count() == 0:
                tech_user = seeded_users[User.Role.TECHNICIAN]
                today_midnight = datetime.combine(
                    timezone.now().astimezone(dt_timezone.utc).date(),
                    datetime.min.time(),
                    tzinfo=dt_timezone.utc,
                )
                active_by_location: dict[str, Pallet] = {}

                for (
                    movement_type,
                    day_offset,
                    hour_utc,
                    pallet_number,
                    barcode,
                    item_name,
                    loc_code,
                    qty,
                ) in SEED_EVENTS:
                    occurred_at = today_midnight + timedelta(days=day_offset, hours=hour_utc)
                    if movement_type == StockMovement.MovementType.LOAD:
                        pallet = Pallet.objects.create(
                            pallet_number=pallet_number,
                            barcode=barcode,
                            item_name=item_name,
                            quantity=qty,
                            status=Pallet.Status.IN_STOCK,
                            location=locations[loc_code],
                            loaded_at=occurred_at,
                            loaded_by=tech_user,
                        )
                        active_by_location[loc_code] = pallet
                    else:
                        pallet = active_by_location.pop(loc_code)
                        pallet.status = Pallet.Status.UNLOADED
                        pallet.location = None
                        pallet.unloaded_at = occurred_at
                        pallet.unloaded_by = tech_user
                        pallet.save(
                            update_fields=["status", "location", "unloaded_at", "unloaded_by"]
                        )

                    StockMovement.objects.create(
                        movement_type=movement_type,
                        occurred_at=occurred_at,
                        performed_by=tech_user,
                        pallet=pallet,
                        pallet_number=pallet_number,
                        barcode=barcode,
                        item_name=item_name,
                        quantity=qty,
                        location_code=loc_code,
                    )

        self.stdout.write(self.style.SUCCESS("Demo data seeded successfully."))
