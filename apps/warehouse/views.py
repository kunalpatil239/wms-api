from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.permissions import IsAuditorOrAdmin, IsTechnicianOrAdmin
from apps.warehouse.models import Pallet, Shuttle, StockMovement, StorageLocation
from apps.warehouse.serializers import (
    LoadPalletSerializer,
    PalletSerializer,
    ShuttleSerializer,
    StockMovementSerializer,
    StorageLocationSerializer,
    UnloadPalletSerializer,
)
from apps.warehouse.services import (
    STORAGE_CAPACITY,
    DomainError,
    compute_7_day_history,
    load_pallet,
    unload_pallet,
)


class WarehouseMapView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, _request: Request) -> Response:
        locations = list(
            StorageLocation.objects.select_related("current_pallet", "current_pallet__loaded_by")
            .all()
            .order_by("row", "column")
        )
        occupied_count = sum(
            1
            for loc in locations
            if not loc.is_transfer_point
            and (pallet := getattr(loc, "current_pallet", None)) is not None
            and pallet.status == Pallet.Status.IN_STOCK
        )
        free_count = max(0, STORAGE_CAPACITY - occupied_count)
        return Response(
            {
                "capacity": STORAGE_CAPACITY,
                "occupied_count": occupied_count,
                "free_count": free_count,
                "locations": StorageLocationSerializer(locations, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class LoadPalletView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request: Request) -> Response:
        serializer = LoadPalletSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        target_code = data["location_code"].strip().upper()
        try:
            pallet = load_pallet(
                user=request.user,
                pallet_number=data["pallet_number"],
                barcode=data["barcode"],
                item_name=data["item_name"],
                quantity=data["quantity"],
                location_code=target_code,
            )
        except DomainError as exc:
            headers = {"Retry-After": "1"} if exc.status_code == 503 else None
            return Response(
                {"detail": exc.detail, "code": exc.code},
                status=exc.status_code,
                headers=headers,
            )
        return Response(
            {
                "detail": f"Pallet {pallet.pallet_number} loaded at {target_code}.",
                "location_code": target_code,
                "pallet": PalletSerializer(pallet).data,
            },
            status=status.HTTP_201_CREATED,
        )


class UnloadPalletView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request: Request) -> Response:
        serializer = UnloadPalletSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        target_code = data["location_code"].strip().upper()
        try:
            pallet = unload_pallet(
                user=request.user,
                location_code=target_code,
                expected_pallet_id=data["expected_pallet_id"],
            )
        except DomainError as exc:
            headers = {"Retry-After": "1"} if exc.status_code == 503 else None
            return Response(
                {"detail": exc.detail, "code": exc.code},
                status=exc.status_code,
                headers=headers,
            )
        return Response(
            {
                "detail": f"Pallet {pallet.pallet_number} returned to A1 and unloaded from stock.",
                "location_code": target_code,
                "pallet": PalletSerializer(pallet).data,
            },
            status=status.HTTP_200_OK,
        )


class ShuttleStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, _request: Request) -> Response:
        shuttle = Shuttle.objects.order_by("id").first()
        if shuttle is None:
            return Response(
                {"detail": "No shuttle record found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(ShuttleSerializer(shuttle).data, status=status.HTTP_200_OK)


class AuditorDashboardView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    def get(self, _request: Request) -> Response:
        active_pallets = list(
            Pallet.objects.select_related("location", "loaded_by")
            .filter(status=Pallet.Status.IN_STOCK)
            .order_by("location__row", "location__column")
        )
        occupied_count = len(active_pallets)
        free_count = max(0, STORAGE_CAPACITY - occupied_count)
        utilization_pct = round((occupied_count / STORAGE_CAPACITY) * 100, 1)
        history = compute_7_day_history(live_occupied=occupied_count)
        recent_movements = StockMovement.objects.select_related("performed_by").order_by(
            "-occurred_at", "-id"
        )[:50]
        return Response(
            {
                "capacity": STORAGE_CAPACITY,
                "occupied_count": occupied_count,
                "free_count": free_count,
                "utilization_pct": utilization_pct,
                "timezone": "UTC",
                "window_definition": (
                    "7 consecutive UTC calendar days ending today (T-6..T-1 end-of-day, Today live)"
                ),
                "history": history,
                "pallets": PalletSerializer(active_pallets, many=True).data,
                "recent_movements": StockMovementSerializer(recent_movements, many=True).data,
            },
            status=status.HTTP_200_OK,
        )
