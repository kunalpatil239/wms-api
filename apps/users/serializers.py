from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.users.models import User

ASSIGNABLE_ROLES = (User.Role.AUDITOR, User.Role.TECHNICIAN)


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(trim_whitespace=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "role",
            "is_active",
            "is_protected_demo",
            "date_joined",
        ]
        read_only_fields = fields


def _validate_password_value(password: str, user: User | None = None) -> str:
    if not password or any(ch.isspace() for ch in password):
        raise serializers.ValidationError("Password must not be empty or contain whitespace.")
    if len(password) < 8 or len(password) > 128:
        raise serializers.ValidationError("Password must be between 8 and 128 characters.")
    password_validation.validate_password(password, user=user)
    return password


class CreateUserSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, trim_whitespace=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES)

    def validate_username(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise serializers.ValidationError("Username must be non-empty without whitespace.")
        try:
            User.username_validator(cleaned)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        if User.objects.filter(username=cleaned).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return cleaned

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        username = str(attrs.get("username", ""))
        password = str(attrs.get("password", ""))
        attrs["password"] = _validate_password_value(password, user=User(username=username))
        return attrs


class UpdateUserSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES, required=False)
    password = serializers.CharField(write_only=True, trim_whitespace=False, required=False)
    is_active = serializers.BooleanField(required=False)

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if not attrs:
            raise serializers.ValidationError("At least one updatable field is required.")
        if "password" in attrs:
            user = self.context.get("target_user")
            attrs["password"] = _validate_password_value(str(attrs["password"]), user=user)
        return attrs
