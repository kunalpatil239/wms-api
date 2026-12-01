from django.conf import settings
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.users.models import User
from apps.users.permissions import IsAdminRole, _is_admin
from apps.users.serializers import (
    CreateUserSerializer,
    LoginSerializer,
    UpdateUserSerializer,
    UserSerializer,
)


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def get_throttles(self):
        if settings.WMS_HOSTED:
            return [ScopedRateThrottle()]
        return []

    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = serializer.validated_data["username"]
        password = serializer.validated_data["password"]

        user = authenticate(request=request, username=username, password=password)
        if user is None or not user.is_active:
            return Response(
                {"detail": "Invalid username or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token.key,
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, _request: Request) -> Response:
        # DRF authtoken stores one token per user. Client discards its token locally
        # so one session logging out does not invalidate concurrent sessions using
        # the same shared demo account.
        return Response({"detail": "Logged out."}, status=status.HTTP_200_OK)


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        return Response(UserSerializer(request.user).data, status=status.HTTP_200_OK)


class UserListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, _request: Request) -> Response:
        users = User.objects.all().order_by("id")
        return Response(UserSerializer(users, many=True).data, status=status.HTTP_200_OK)

    def post(self, request: Request) -> Response:
        serializer = CreateUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with transaction.atomic():
            user = User.objects.create_user(
                username=data["username"],
                password=data["password"],
                role=data["role"],
                is_active=True,
                is_protected_demo=False,
            )
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


def _other_active_admins_exist(exclude_user_id: int) -> bool:
    return (
        User.objects.filter(is_active=True)
        .filter(Q(role=User.Role.ADMIN) | Q(is_superuser=True))
        .exclude(id=exclude_user_id)
        .exists()
    )


class UserDetailView(APIView):
    permission_classes = [IsAdminRole]

    def patch(self, request: Request, user_id: int) -> Response:
        with transaction.atomic():
            target = get_object_or_404(User, id=user_id)
            if target.is_protected_demo:
                return Response(
                    {"detail": "Protected demo accounts cannot be modified."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            serializer = UpdateUserSerializer(data=request.data, context={"target_user": target})
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data

            is_self = target.id == request.user.id
            if is_self and data.get("is_active") is False:
                return Response(
                    {"detail": "You cannot deactivate your own account."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if is_self and "role" in data and data["role"] != target.role:
                return Response(
                    {"detail": "You cannot change your own role."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            loses_admin = (
                _is_admin(target)
                and target.is_active
                and (
                    data.get("is_active") is False
                    or ("role" in data and data["role"] != User.Role.ADMIN)
                )
            )
            if loses_admin and not _other_active_admins_exist(target.id):
                return Response(
                    {"detail": "Cannot remove or demote the last active admin."},
                    status=status.HTTP_409_CONFLICT,
                )

            revoke_tokens = False
            update_fields: list[str] = []
            if "role" in data and target.role != data["role"]:
                target.role = data["role"]
                update_fields.append("role")
            if "is_active" in data and target.is_active != data["is_active"]:
                target.is_active = data["is_active"]
                update_fields.append("is_active")
                if not target.is_active:
                    revoke_tokens = True
            if "password" in data:
                target.set_password(data["password"])
                update_fields.append("password")
                revoke_tokens = True
            if update_fields:
                target.save(update_fields=update_fields)
            if revoke_tokens:
                Token.objects.filter(user=target).delete()

        return Response(UserSerializer(target).data, status=status.HTTP_200_OK)

    def delete(self, request: Request, user_id: int) -> Response:
        with transaction.atomic():
            target = get_object_or_404(User, id=user_id)
            if target.is_protected_demo:
                return Response(
                    {"detail": "Protected demo accounts cannot be removed."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if target.id == request.user.id:
                return Response(
                    {"detail": "You cannot remove your own access."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if _is_admin(target) and target.is_active and not _other_active_admins_exist(target.id):
                return Response(
                    {"detail": "Cannot remove the last active admin."},
                    status=status.HTTP_409_CONFLICT,
                )
            target.is_active = False
            target.save(update_fields=["is_active"])
            Token.objects.filter(user=target).delete()

        return Response(UserSerializer(target).data, status=status.HTTP_200_OK)
