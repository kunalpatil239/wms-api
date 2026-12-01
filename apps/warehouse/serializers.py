from rest_framework import serializers

from apps.warehouse.models import Pallet, Shuttle, StockMovement, StorageLocation


class PalletSerializer(serializers.ModelSerializer):
    location_code = serializers.SerializerMethodField()
    loaded_by = serializers.SerializerMethodField()

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "item_name",
            "quantity",
            "status",
            "location_code",
            "loaded_at",
            "loaded_by",
        ]

    def get_location_code(self, obj: Pallet) -> str | None:
        return obj.location.code if obj.location else None

    def get_loaded_by(self, obj: Pallet) -> str | None:
        return obj.loaded_by.username if obj.loaded_by else None


class StorageLocationSerializer(serializers.ModelSerializer):
    is_occupied = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = StorageLocation
        fields = [
            "code",
            "column",
            "row",
            "is_transfer_point",
            "is_occupied",
            "pallet",
        ]

    def get_is_occupied(self, obj: StorageLocation) -> bool:
        pallet = getattr(obj, "current_pallet", None)
        return pallet is not None and pallet.status == Pallet.Status.IN_STOCK

    def get_pallet(self, obj: StorageLocation) -> dict[str, object] | None:
        pallet = getattr(obj, "current_pallet", None)
        if pallet is None or pallet.status != Pallet.Status.IN_STOCK:
            return None
        return PalletSerializer(pallet).data


class LoadPalletSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=64, trim_whitespace=True)
    barcode = serializers.CharField(max_length=128, trim_whitespace=True)
    item_name = serializers.CharField(max_length=255, trim_whitespace=True)
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)
    location_code = serializers.CharField(max_length=2, trim_whitespace=True)


class UnloadPalletSerializer(serializers.Serializer):
    location_code = serializers.CharField(max_length=2, trim_whitespace=True)
    expected_pallet_id = serializers.IntegerField(min_value=1)


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = [
            "identifier",
            "status",
            "battery_percentage",
            "updated_at",
        ]


class StockMovementSerializer(serializers.ModelSerializer):
    performed_by = serializers.SerializerMethodField()

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "movement_type",
            "occurred_at",
            "performed_by",
            "pallet_number",
            "barcode",
            "item_name",
            "quantity",
            "location_code",
        ]

    def get_performed_by(self, obj: StockMovement) -> str | None:
        return obj.performed_by.username if obj.performed_by else None
