import os
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import patch

from django.core.management import call_command
from rest_framework import status
from rest_framework.test import APITestCase

from apps.users.models import User
from apps.warehouse.models import Pallet, StockMovement, StorageLocation
from apps.warehouse.services import compute_7_day_history


class WarehouseApiTests(APITestCase):
    def setUp(self) -> None:
        self.env = {
            "EVAL_ADMIN_USERNAME": "test_admin",
            "EVAL_ADMIN_PASSWORD": "TestAdminPass123!",
            "EVAL_AUDITOR_USERNAME": "test_auditor",
            "EVAL_AUDITOR_PASSWORD": "TestAuditPass123!",
            "EVAL_TECHNICIAN_USERNAME": "test_tech",
            "EVAL_TECHNICIAN_PASSWORD": "TestTechPass123!",
        }
        with patch.dict(os.environ, self.env, clear=False):
            call_command("seed_demo")

        self.admin = User.objects.get(username="test_admin")
        self.auditor = User.objects.get(username="test_auditor")
        self.tech = User.objects.get(username="test_tech")

    def _auth_as(self, username: str, password: str) -> None:
        res = self.client.post(
            "/api/auth/login/",
            {"username": username, "password": password},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {res.data['token']}")

    def test_rbac_across_warehouse_shuttle_and_dashboard(self) -> None:
        self._auth_as("test_auditor", "TestAuditPass123!")
        self.assertEqual(self.client.get("/api/warehouse/map/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/shuttle/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/dashboard/").status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.client.post(
                "/api/warehouse/load/",
                {
                    "pallet_number": "PLT-X",
                    "barcode": "BC-X",
                    "item_name": "Item X",
                    "quantity": 1,
                    "location_code": "B3",
                },
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                "/api/warehouse/unload/",
                {"location_code": "A2", "expected_pallet_id": 1},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self._auth_as("test_tech", "TestTechPass123!")
        self.assertEqual(self.client.get("/api/warehouse/map/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/shuttle/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/dashboard/").status_code, status.HTTP_403_FORBIDDEN)

    def test_load_validation_a1_guard_conflicts_and_reuse_after_unload(self) -> None:
        self._auth_as("test_tech", "TestTechPass123!")

        # A1 rejected for load and unload.
        a1_load = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-A1",
                "barcode": "BC-A1",
                "item_name": "Transfer Test",
                "quantity": 5,
                "location_code": "A1",
            },
            format="json",
        )
        self.assertEqual(a1_load.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(a1_load.data["code"], "transfer_point_forbidden")

        a1_unload = self.client.post(
            "/api/warehouse/unload/",
            {"location_code": "A1", "expected_pallet_id": 1},
            format="json",
        )
        self.assertEqual(a1_unload.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(a1_unload.data["code"], "transfer_point_forbidden")

        # Invalid coordinate Z9 rejected.
        bad_loc = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-Z9",
                "barcode": "BC-Z9",
                "item_name": "Invalid Loc",
                "quantity": 1,
                "location_code": "Z9",
            },
            format="json",
        )
        self.assertEqual(bad_loc.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(bad_loc.data["code"], "invalid_location")

        # Invalid quantities: 0, boolean True, oversized 2**63 all return 400 cleanly.
        for bad_qty in (0, True, 2**63):
            res = self.client.post(
                "/api/warehouse/load/",
                {
                    "pallet_number": "PLT-BADQ",
                    "barcode": "BC-BADQ",
                    "item_name": "Bad Qty",
                    "quantity": bad_qty,
                    "location_code": "B3",
                },
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing expected_pallet_id rejected with 400.
        self.assertEqual(
            self.client.post(
                "/api/warehouse/unload/",
                {"location_code": "B3"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Unload of empty cell B3 returns 409 with location_empty code.
        empty_unload = self.client.post(
            "/api/warehouse/unload/",
            {"location_code": "B3", "expected_pallet_id": 9999},
            format="json",
        )
        self.assertEqual(empty_unload.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(empty_unload.data["code"], "location_empty")

        # Valid load with lowercase location_code normalized to B3.
        load_res = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-NEW-1",
                "barcode": "BC-NEW-1",
                "item_name": "Motor Assembly",
                "quantity": 12,
                "location_code": "b3",
            },
            format="json",
        )
        self.assertEqual(load_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(load_res.data["location_code"], "B3")
        pallet_id = load_res.data["pallet"]["id"]

        # Occupied cell rejected with 409 and code=location_occupied.
        occ_res = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-NEW-2",
                "barcode": "BC-NEW-2",
                "item_name": "Other Item",
                "quantity": 3,
                "location_code": "B3",
            },
            format="json",
        )
        self.assertEqual(occ_res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(occ_res.data["code"], "location_occupied")

        # Duplicate active pallet_number rejected with code=duplicate_pallet.
        dup_pallet = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-NEW-1",
                "barcode": "BC-NEW-99",
                "item_name": "Dup Pallet",
                "quantity": 3,
                "location_code": "C2",
            },
            format="json",
        )
        self.assertEqual(dup_pallet.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(dup_pallet.data["code"], "duplicate_pallet")

        # Duplicate active barcode rejected with code=duplicate_barcode.
        dup_barcode = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-NEW-99",
                "barcode": "BC-NEW-1",
                "item_name": "Dup Barcode",
                "quantity": 3,
                "location_code": "C2",
            },
            format="json",
        )
        self.assertEqual(dup_barcode.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(dup_barcode.data["code"], "duplicate_barcode")

        # Unload B3 cleanly.
        unload_res = self.client.post(
            "/api/warehouse/unload/",
            {"location_code": "B3", "expected_pallet_id": pallet_id},
            format="json",
        )
        self.assertEqual(unload_res.status_code, status.HTTP_200_OK)

        # Reuse same pallet_number and barcode after unload succeeds.
        reuse_res = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-NEW-1",
                "barcode": "BC-NEW-1",
                "item_name": "Motor Assembly Re-Entry",
                "quantity": 10,
                "location_code": "C2",
            },
            format="json",
        )
        self.assertEqual(reuse_res.status_code, status.HTTP_201_CREATED)

    def test_aba_unload_mismatch_returns_409_and_preserves_new_pallet(self) -> None:
        self._auth_as("test_tech", "TestTechPass123!")

        load1 = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-ABA-1",
                "barcode": "BC-ABA-1",
                "item_name": "First",
                "quantity": 1,
                "location_code": "E3",
            },
            format="json",
        )
        pallet1_id = load1.data["pallet"]["id"]

        self.assertEqual(
            self.client.post(
                "/api/warehouse/unload/",
                {"location_code": "E3", "expected_pallet_id": pallet1_id},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )

        load2 = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-ABA-2",
                "barcode": "BC-ABA-2",
                "item_name": "Second",
                "quantity": 2,
                "location_code": "E3",
            },
            format="json",
        )
        pallet2_id = load2.data["pallet"]["id"]

        stale = self.client.post(
            "/api/warehouse/unload/",
            {"location_code": "E3", "expected_pallet_id": pallet1_id},
            format="json",
        )
        self.assertEqual(stale.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(stale.data["code"], "stale_occupant")

        slot_e3 = StorageLocation.objects.get(code="E3")
        self.assertEqual(slot_e3.current_pallet.id, pallet2_id)
        self.assertEqual(slot_e3.current_pallet.status, Pallet.Status.IN_STOCK)

    def test_dashboard_7_day_history_live_consistency_and_seed_idempotency(self) -> None:
        self._auth_as("test_auditor", "TestAuditPass123!")
        dash = self.client.get("/api/dashboard/")
        self.assertEqual(dash.status_code, status.HTTP_200_OK)
        self.assertEqual(dash.data["capacity"], 24)
        self.assertEqual(dash.data["occupied_count"], 10)
        self.assertEqual(dash.data["free_count"], 14)
        self.assertEqual(len(dash.data["history"]), 7)
        self.assertEqual(dash.data["history"][0]["occupied"], 9)
        self.assertTrue(dash.data["history"][-1]["is_today"])
        self.assertEqual(dash.data["history"][-1]["occupied"], 10)
        for day in dash.data["history"]:
            self.assertEqual(day["occupied"] + day["free"], 24)

        self._auth_as("test_admin", "TestAdminPass123!")
        load_res = self.client.post(
            "/api/warehouse/load/",
            {
                "pallet_number": "PLT-LIVE-1",
                "barcode": "BC-LIVE-1",
                "item_name": "Live Item",
                "quantity": 4,
                "location_code": "E5",
            },
            format="json",
        )
        self.assertEqual(load_res.status_code, status.HTTP_201_CREATED)

        dash_after = self.client.get("/api/dashboard/")
        self.assertEqual(dash_after.data["occupied_count"], 11)
        self.assertEqual(dash_after.data["free_count"], 13)
        self.assertEqual(dash_after.data["history"][-1]["occupied"], 11)
        self.assertEqual(dash_after.data["history"][-1]["free"], 13)

        count_before = StockMovement.objects.count()
        with patch.dict(os.environ, self.env, clear=False):
            call_command("seed_demo")
        self.assertEqual(StockMovement.objects.count(), count_before)
        self.assertEqual(Pallet.objects.filter(status=Pallet.Status.IN_STOCK).count(), 11)

    def test_compute_7_day_history_exact_utc_midnight_and_pre_window_boundaries(self) -> None:
        StockMovement.objects.all().delete()
        ref = datetime(2026, 11, 29, 12, 0, tzinfo=dt_timezone.utc)
        t_minus_6_midnight = datetime(2026, 11, 23, 0, 0, tzinfo=dt_timezone.utc)
        t_minus_7_late = t_minus_6_midnight - timedelta(seconds=1)
        t_minus_5_midnight = datetime(2026, 11, 24, 0, 0, tzinfo=dt_timezone.utc)

        # Before T-6 window -> baseline of 3.
        for idx in range(3):
            StockMovement.objects.create(
                movement_type=StockMovement.MovementType.LOAD,
                occurred_at=t_minus_7_late,
                performed_by=self.tech,
                pallet_number=f"P-BASE-{idx}",
                barcode=f"B-BASE-{idx}",
                item_name="Base",
                quantity=1,
                location_code="A2",
            )
        # Exactly at 00:00:00 UTC of T-6 -> counted on T-6 (total 4).
        StockMovement.objects.create(
            movement_type=StockMovement.MovementType.LOAD,
            occurred_at=t_minus_6_midnight,
            performed_by=self.tech,
            pallet_number="P-T6",
            barcode="B-T6",
            item_name="T6",
            quantity=1,
            location_code="A3",
        )
        # Exactly at 00:00:00 UTC of T-5 -> NOT counted on T-6; counted on T-5 (total 5).
        StockMovement.objects.create(
            movement_type=StockMovement.MovementType.LOAD,
            occurred_at=t_minus_5_midnight,
            performed_by=self.tech,
            pallet_number="P-T5",
            barcode="B-T5",
            item_name="T5",
            quantity=1,
            location_code="A4",
        )

        hist = compute_7_day_history(now_utc=ref, live_occupied=5)
        self.assertEqual(len(hist), 7)
        self.assertEqual(hist[0]["date"], "2026-11-23")
        self.assertEqual(hist[0]["occupied"], 4)
        self.assertEqual(hist[1]["date"], "2026-11-24")
        self.assertEqual(hist[1]["occupied"], 5)
        self.assertEqual(hist[-1]["date"], "2026-11-29")
        self.assertEqual(hist[-1]["occupied"], 5)
        self.assertTrue(hist[-1]["is_today"])
