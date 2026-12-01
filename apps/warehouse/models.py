from django.conf import settings
from django.db import models
from django.db.models import Q


class StorageLocation(models.Model):
    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    is_transfer_point = models.BooleanField(default=False)

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="unique_grid_column_row"),
            models.CheckConstraint(
                condition=Q(column__in=["A", "B", "C", "D", "E"]) & Q(row__gte=1, row__lte=5),
                name="valid_grid_coordinates",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class Pallet(models.Model):
    class Status(models.TextChoices):
        IN_STOCK = "IN_STOCK", "In Stock"
        UNLOADED = "UNLOADED", "Unloaded"

    pallet_number = models.CharField(max_length=64)
    barcode = models.CharField(max_length=128)
    item_name = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.IN_STOCK,
    )
    location = models.OneToOneField(
        StorageLocation,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="current_pallet",
    )
    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="loaded_pallets",
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="unloaded_pallets",
    )

    class Meta:
        ordering = ["-loaded_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=Q(status="IN_STOCK"),
                name="unique_active_pallet_number",
            ),
            models.UniqueConstraint(
                fields=["barcode"],
                condition=Q(status="IN_STOCK"),
                name="unique_active_barcode",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1),
                name="pallet_quantity_gte_1",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="IN_STOCK", location__isnull=False)
                    | Q(status="UNLOADED", location__isnull=True)
                ),
                name="pallet_status_location_consistency",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pallet_number} ({self.status})"


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        LOAD = "LOAD", "Load"
        UNLOAD = "UNLOAD", "Unload"

    movement_type = models.CharField(max_length=10, choices=MovementType.choices)
    occurred_at = models.DateTimeField(db_index=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stock_movements",
    )
    pallet = models.ForeignKey(
        Pallet,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movements",
    )
    pallet_number = models.CharField(max_length=64)
    barcode = models.CharField(max_length=128)
    item_name = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    location_code = models.CharField(max_length=2)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(movement_type__in=["LOAD", "UNLOAD"]),
                name="valid_stock_movement_type",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1),
                name="stock_movement_quantity_gte_1",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.movement_type} {self.pallet_number} @ {self.location_code}"


class Shuttle(models.Model):
    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=32, default="IDLE")
    battery_percentage = models.PositiveSmallIntegerField(default=88)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percentage__lte=100),
                name="shuttle_battery_lte_100",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.identifier} ({self.status}, {self.battery_percentage}%)"
