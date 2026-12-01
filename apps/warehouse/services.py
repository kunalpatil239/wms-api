from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.users.models import User
from apps.warehouse.models import Pallet, StockMovement, StorageLocation

STORAGE_CAPACITY = 24
MAX_PALLET_QUANTITY = 1_000_000
ALL_GRID_CODES = {f"{col}{row}" for col in ("A", "B", "C", "D", "E") for row in (1, 2, 3, 4, 5)}


class DomainError(Exception):
    def __init__(self, detail: str, status_code: int, code: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


def _normalize_storage_code(raw_code: str) -> str:
    code = raw_code.strip().upper()
    if code not in ALL_GRID_CODES:
        raise DomainError(
            "Invalid grid location code. Expected A1 through E5.",
            400,
            "invalid_location",
        )
    if code == "A1":
        raise DomainError(
            "A1 is the transient transfer point and cannot store pallets.",
            400,
            "transfer_point_forbidden",
        )
    return code


def load_pallet(
    *,
    user: User,
    pallet_number: str,
    barcode: str,
    item_name: str,
    quantity: int,
    location_code: str,
) -> Pallet:
    cleaned_pallet = pallet_number.strip()
    cleaned_barcode = barcode.strip()
    cleaned_item = item_name.strip()
    if not cleaned_pallet or not cleaned_barcode or not cleaned_item:
        raise DomainError(
            "Pallet number, barcode, and item name are required.",
            400,
            "invalid_input",
        )
    if isinstance(quantity, bool) or quantity < 1 or quantity > MAX_PALLET_QUANTITY:
        raise DomainError(
            f"Quantity must be an integer between 1 and {MAX_PALLET_QUANTITY}.",
            400,
            "invalid_input",
        )

    target_code = _normalize_storage_code(location_code)
    now_utc = timezone.now()

    try:
        with transaction.atomic():
            location = StorageLocation.objects.select_for_update().get(code=target_code)
            if location.is_transfer_point:
                raise DomainError(
                    "A1 is the transient transfer point and cannot store pallets.",
                    400,
                    "transfer_point_forbidden",
                )

            if Pallet.objects.filter(location=location, status=Pallet.Status.IN_STOCK).exists():
                raise DomainError(
                    f"Location {target_code} is already occupied.",
                    409,
                    "location_occupied",
                )

            if Pallet.objects.filter(
                pallet_number=cleaned_pallet, status=Pallet.Status.IN_STOCK
            ).exists():
                raise DomainError(
                    f"Pallet number '{cleaned_pallet}' is already in warehouse stock.",
                    409,
                    "duplicate_pallet",
                )

            if Pallet.objects.filter(
                barcode=cleaned_barcode, status=Pallet.Status.IN_STOCK
            ).exists():
                raise DomainError(
                    f"Barcode '{cleaned_barcode}' is already in warehouse stock.",
                    409,
                    "duplicate_barcode",
                )

            pallet = Pallet.objects.create(
                pallet_number=cleaned_pallet,
                barcode=cleaned_barcode,
                item_name=cleaned_item,
                quantity=quantity,
                status=Pallet.Status.IN_STOCK,
                location=location,
                loaded_at=now_utc,
                loaded_by=user,
            )

            StockMovement.objects.create(
                movement_type=StockMovement.MovementType.LOAD,
                occurred_at=now_utc,
                performed_by=user,
                pallet=pallet,
                pallet_number=pallet.pallet_number,
                barcode=pallet.barcode,
                item_name=pallet.item_name,
                quantity=pallet.quantity,
                location_code=target_code,
            )
            return pallet
    except StorageLocation.DoesNotExist as exc:
        raise DomainError(
            f"Storage location {target_code} does not exist.",
            400,
            "invalid_location",
        ) from exc
    except IntegrityError as exc:
        raise DomainError(
            "Concurrent modification or duplicate active pallet/barcode conflict.",
            409,
            "integrity_conflict",
        ) from exc
    except OperationalError as exc:
        raise DomainError("Database temporarily busy; please retry.", 503, "db_busy") from exc


def unload_pallet(
    *,
    user: User,
    location_code: str,
    expected_pallet_id: int,
) -> Pallet:
    target_code = _normalize_storage_code(location_code)
    if isinstance(expected_pallet_id, bool) or expected_pallet_id < 1:
        raise DomainError(
            "expected_pallet_id must be a positive integer.",
            400,
            "invalid_input",
        )

    now_utc = timezone.now()

    try:
        with transaction.atomic():
            location = StorageLocation.objects.select_for_update().get(code=target_code)
            pallet = (
                Pallet.objects.select_for_update()
                .filter(location=location, status=Pallet.Status.IN_STOCK)
                .first()
            )
            if pallet is None:
                raise DomainError(
                    f"Location {target_code} is already empty.",
                    409,
                    "location_empty",
                )

            if pallet.id != expected_pallet_id:
                raise DomainError(
                    f"Location {target_code} occupant changed in another session. "
                    "Refresh the map and try again.",
                    409,
                    "stale_occupant",
                )

            pallet.status = Pallet.Status.UNLOADED
            pallet.location = None
            pallet.unloaded_at = now_utc
            pallet.unloaded_by = user
            pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])

            StockMovement.objects.create(
                movement_type=StockMovement.MovementType.UNLOAD,
                occurred_at=now_utc,
                performed_by=user,
                pallet=pallet,
                pallet_number=pallet.pallet_number,
                barcode=pallet.barcode,
                item_name=pallet.item_name,
                quantity=pallet.quantity,
                location_code=target_code,
            )
            return pallet
    except StorageLocation.DoesNotExist as exc:
        raise DomainError(
            f"Storage location {target_code} does not exist.",
            400,
            "invalid_location",
        ) from exc
    except IntegrityError as exc:
        raise DomainError(
            "Concurrent unload conflict; please refresh.",
            409,
            "integrity_conflict",
        ) from exc
    except OperationalError as exc:
        raise DomainError("Database temporarily busy; please retry.", 503, "db_busy") from exc


def compute_7_day_history(
    now_utc: datetime | None = None,
    *,
    live_occupied: int | None = None,
) -> list[dict[str, object]]:
    ref = (now_utc or timezone.now()).astimezone(dt_timezone.utc)
    today_date = ref.date()
    today_midnight_dt = datetime.combine(today_date, datetime.min.time(), tzinfo=dt_timezone.utc)
    window_start_date = today_date - timedelta(days=6)
    window_start_dt = datetime.combine(
        window_start_date, datetime.min.time(), tzinfo=dt_timezone.utc
    )

    pre_counts = StockMovement.objects.filter(occurred_at__lt=window_start_dt).aggregate(
        loads=Count("id", filter=Q(movement_type=StockMovement.MovementType.LOAD)),
        unloads=Count("id", filter=Q(movement_type=StockMovement.MovementType.UNLOAD)),
    )
    running = (pre_counts["loads"] or 0) - (pre_counts["unloads"] or 0)

    movements = list(
        StockMovement.objects.filter(
            occurred_at__gte=window_start_dt,
            occurred_at__lt=today_midnight_dt,
        )
        .order_by("occurred_at", "id")
        .values_list("movement_type", "occurred_at")
    )

    idx = 0
    total = len(movements)

    history: list[dict[str, object]] = []
    for day_offset in range(6):
        day_date = window_start_date + timedelta(days=day_offset)
        day_end = datetime.combine(
            day_date + timedelta(days=1), datetime.min.time(), tzinfo=dt_timezone.utc
        )
        while idx < total and movements[idx][1] < day_end:
            m_type = movements[idx][0]
            running += 1 if m_type == StockMovement.MovementType.LOAD else -1
            idx += 1
        occupied = max(0, min(STORAGE_CAPACITY, running))
        history.append(
            {
                "date": day_date.isoformat(),
                "occupied": occupied,
                "free": STORAGE_CAPACITY - occupied,
                "is_today": False,
            }
        )

    raw_live = (
        live_occupied
        if live_occupied is not None
        else Pallet.objects.filter(status=Pallet.Status.IN_STOCK).count()
    )
    clamped_live = max(0, min(STORAGE_CAPACITY, raw_live))
    history.append(
        {
            "date": today_date.isoformat(),
            "occupied": clamped_live,
            "free": STORAGE_CAPACITY - clamped_live,
            "is_today": True,
        }
    )
    return history
