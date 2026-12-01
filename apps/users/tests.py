import os
from unittest.mock import patch

from django.core.management import call_command
from django.db import IntegrityError, OperationalError
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.users.models import User


class AuthAndUserAdminTests(APITestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="admin_u",
            password="StrongPass123!",
            role=User.Role.ADMIN,
            is_protected_demo=False,
        )
        self.auditor = User.objects.create_user(
            username="auditor_u",
            password="StrongPass123!",
            role=User.Role.AUDITOR,
            is_protected_demo=False,
        )
        self.tech = User.objects.create_user(
            username="tech_u",
            password="StrongPass123!",
            role=User.Role.TECHNICIAN,
            is_protected_demo=False,
        )
        self.demo_tech = User.objects.create_user(
            username="demo_technician",
            password="StrongPass123!",
            role=User.Role.TECHNICIAN,
            is_protected_demo=True,
        )

    def _login(self, username: str, password: str) -> str:
        res = self.client.post(
            "/api/auth/login/",
            {"username": username, "password": password},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        return str(res.data["token"])

    def test_health_unauthenticated_and_protected_endpoints_require_auth(self) -> None:
        res = self.client.get("/health/", HTTP_AUTHORIZATION="Token invalid-token")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, {"status": "ok"})

        for path in ("/api/auth/me/", "/api/users/", "/api/warehouse/map/", "/api/dashboard/"):
            unauth = self.client.get(path)
            self.assertEqual(unauth.status_code, status.HTTP_401_UNAUTHORIZED)

        self.assertEqual(self.client.get("/api/schema/").status_code, status.HTTP_404_NOT_FOUND)

        for path in (
            "/api/auth/logout/",
            "/api/users/",
            "/api/warehouse/load/",
            "/api/warehouse/unload/",
        ):
            unauth_post = self.client.post(path, {}, format="json")
            self.assertEqual(unauth_post.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_superuser_sets_admin_role(self) -> None:
        su = User.objects.create_superuser(username="su_1", password="StrongPass123!")
        self.assertEqual(su.role, User.Role.ADMIN)
        self.assertTrue(su.is_superuser)

    def test_client_only_logout_preserves_token_for_concurrent_session(self) -> None:
        token1 = self._login("admin_u", "StrongPass123!")
        token2 = self._login("admin_u", "StrongPass123!")
        self.assertEqual(token1, token2)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token1}")
        logout_res = self.client.post("/api/auth/logout/")
        self.assertEqual(logout_res.status_code, status.HTTP_200_OK)

        # Second concurrent session still succeeds.
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token2}")
        me_res = self.client.get("/api/auth/me/")
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data["username"], "admin_u")

    def test_non_admin_cannot_access_user_admin(self) -> None:
        for username in ("auditor_u", "tech_u"):
            token = self._login(username, "StrongPass123!")
            self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
            self.assertEqual(self.client.get("/api/users/").status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(
                self.client.post(
                    "/api/users/",
                    {"username": "new_u", "password": "NewUserPass99!", "role": "auditor"},
                    format="json",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )

    def test_admin_user_lifecycle_revokes_token_on_reset_and_deactivation(self) -> None:
        admin_token = self._login("admin_u", "StrongPass123!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")

        # Cannot assign admin role when creating user.
        bad_role = self.client.post(
            "/api/users/",
            {"username": "new_admin", "password": "NewUserPass99!", "role": "admin"},
            format="json",
        )
        self.assertEqual(bad_role.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid username characters rejected by Django UnicodeUsernameValidator.
        bad_username = self.client.post(
            "/api/users/",
            {"username": "bad/user!", "password": "NewUserPass99!", "role": "auditor"},
            format="json",
        )
        self.assertEqual(bad_username.status_code, status.HTTP_400_BAD_REQUEST)

        # Password too similar to username rejected by UserAttributeSimilarityValidator.
        similar_pass = self.client.post(
            "/api/users/",
            {"username": "warehouse_worker", "password": "warehouse_worker", "role": "auditor"},
            format="json",
        )
        self.assertEqual(similar_pass.status_code, status.HTTP_400_BAD_REQUEST)

        # Create technician user.
        create_res = self.client.post(
            "/api/users/",
            {"username": "worker_1", "password": "NewUserPass99!", "role": "technician"},
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        worker_id = create_res.data["id"]

        # Cannot promote existing user to admin via PATCH.
        bad_patch = self.client.patch(
            f"/api/users/{worker_id}/",
            {"role": "admin"},
            format="json",
        )
        self.assertEqual(bad_patch.status_code, status.HTTP_400_BAD_REQUEST)

        # Worker logs in and acquires token.
        worker_token = self._login("worker_1", "NewUserPass99!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {worker_token}")
        self.assertEqual(self.client.get("/api/auth/me/").status_code, status.HTTP_200_OK)

        # Admin resets password -> worker token immediately revoked.
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")
        reset_res = self.client.patch(
            f"/api/users/{worker_id}/",
            {"password": "RotatedPass99!", "role": "auditor"},
            format="json",
        )
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)
        self.assertEqual(reset_res.data["role"], "auditor")

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {worker_token}")
        self.assertEqual(
            self.client.get("/api/auth/me/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        # New password works, then PATCH is_active=false revokes new token immediately.
        worker_token_2 = self._login("worker_1", "RotatedPass99!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")
        patch_deact = self.client.patch(
            f"/api/users/{worker_id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(patch_deact.status_code, status.HTTP_200_OK)
        self.assertFalse(patch_deact.data["is_active"])
        self.assertFalse(Token.objects.filter(user_id=worker_id).exists())

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {worker_token_2}")
        self.assertEqual(
            self.client.get("/api/auth/me/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        # Reactivate, log in again, then DELETE deactivates and revokes token.
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")
        self.assertEqual(
            self.client.patch(
                f"/api/users/{worker_id}/", {"is_active": True}, format="json"
            ).status_code,
            status.HTTP_200_OK,
        )
        worker_token_3 = self._login("worker_1", "RotatedPass99!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")
        del_res = self.client.delete(f"/api/users/{worker_id}/")
        self.assertEqual(del_res.status_code, status.HTTP_200_OK)
        self.assertFalse(del_res.data["is_active"])

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {worker_token_3}")
        self.assertEqual(
            self.client.get("/api/auth/me/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        login_after = self.client.post(
            "/api/auth/login/",
            {"username": "worker_1", "password": "RotatedPass99!"},
            format="json",
        )
        self.assertEqual(login_after.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_admin_guards_self_last_admin_and_protected_demo(self) -> None:
        admin_token = self._login("admin_u", "StrongPass123!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")

        # Self-deactivation and self-role-change blocked.
        self.assertEqual(
            self.client.delete(f"/api/users/{self.admin.id}/").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/users/{self.admin.id}/",
                {"role": "auditor"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Last active admin 409 guard when _other_active_admins_exist returns False.
        second_admin = User.objects.create_user(
            username="admin_2",
            password="StrongPass123!",
            role=User.Role.ADMIN,
        )
        with patch("apps.users.views._other_active_admins_exist", return_value=False):
            last_admin_del = self.client.delete(f"/api/users/{second_admin.id}/")
            self.assertEqual(last_admin_del.status_code, status.HTTP_409_CONFLICT)

        # Protected demo user cannot be modified (password/role/is_active) or deactivated.
        for payload in (
            {"password": "ChangedDemo99!"},
            {"role": "auditor"},
            {"is_active": False},
        ):
            self.assertEqual(
                self.client.patch(
                    f"/api/users/{self.demo_tech.id}/",
                    payload,
                    format="json",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )
        self.assertEqual(
            self.client.delete(f"/api/users/{self.demo_tech.id}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_global_exception_handler_maps_operational_and_integrity_errors(self) -> None:
        admin_token = self._login("admin_u", "StrongPass123!")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_token}")

        with patch(
            "apps.users.views.User.objects.create_user", side_effect=OperationalError("busy")
        ):
            res_503 = self.client.post(
                "/api/users/",
                {"username": "busy_u", "password": "NewUserPass99!", "role": "auditor"},
                format="json",
            )
            self.assertEqual(res_503.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            self.assertEqual(res_503.headers.get("Retry-After"), "1")
            self.assertEqual(res_503.data["code"], "db_busy")

        with patch(
            "apps.users.views.User.objects.create_user", side_effect=IntegrityError("unique")
        ):
            res_409 = self.client.post(
                "/api/users/",
                {"username": "dup_u", "password": "NewUserPass99!", "role": "auditor"},
                format="json",
            )
            self.assertEqual(res_409.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(res_409.data["code"], "integrity_conflict")

    def test_seed_demo_idempotency_and_password_rotation_revokes_token(self) -> None:
        env = {
            "EVAL_ADMIN_USERNAME": "seed_adm_1",
            "EVAL_ADMIN_PASSWORD": "SeedAdminPass123!",
            "EVAL_AUDITOR_USERNAME": "seed_aud_1",
            "EVAL_AUDITOR_PASSWORD": "SeedAuditPass123!",
            "EVAL_TECHNICIAN_USERNAME": "seed_tech_1",
            "EVAL_TECHNICIAN_PASSWORD": "SeedTechPass123!",
        }
        with patch.dict(os.environ, env, clear=False):
            call_command("seed_demo")
            call_command("seed_demo")

        # Existing non-demo user preserved; old protected demo_tech deactivated.
        self.assertTrue(User.objects.filter(username="auditor_u", is_active=True).exists())
        self.demo_tech.refresh_from_db()
        self.assertFalse(self.demo_tech.is_active)
        self.assertFalse(self.demo_tech.is_protected_demo)

        # Log in as seeded admin, then rotate password via seed_demo -> old token revoked.
        old_token = self._login("seed_adm_1", "SeedAdminPass123!")
        rotated_env = dict(env, EVAL_ADMIN_PASSWORD="SeedAdminPassRotated999!")
        with patch.dict(os.environ, rotated_env, clear=False):
            call_command("seed_demo")

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {old_token}")
        self.assertEqual(self.client.get("/api/auth/me/").status_code, status.HTTP_401_UNAUTHORIZED)
        self._login("seed_adm_1", "SeedAdminPassRotated999!")
