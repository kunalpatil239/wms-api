from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.users.models import User


def _is_admin(user: User) -> bool:
    return bool(user.role == User.Role.ADMIN or user.is_superuser)


class IsAdminRole(BasePermission):
    message = "Admin role required."

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and _is_admin(user))


class IsTechnicianOrAdmin(BasePermission):
    message = "Technician or Admin role required."

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        if not (user and user.is_authenticated and user.is_active):
            return False
        return _is_admin(user) or user.role == User.Role.TECHNICIAN


class IsAuditorOrAdmin(BasePermission):
    message = "Auditor or Admin role required."

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        if not (user and user.is_authenticated and user.is_active):
            return False
        return _is_admin(user) or user.role == User.Role.AUDITOR
