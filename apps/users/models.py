from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class CustomUserManager(UserManager["User"]):
    def create_superuser(
        self,
        username: str,
        email: str | None = None,
        password: str | None = None,
        **extra_fields: object,
    ) -> "User":
        extra_fields.setdefault("role", User.Role.ADMIN)
        return super().create_superuser(username, email=email, password=password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        AUDITOR = "auditor", "Auditor"
        TECHNICIAN = "technician", "Technician"

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.AUDITOR,
    )
    is_protected_demo = models.BooleanField(default=False)

    objects = CustomUserManager()

    def __str__(self) -> str:
        return f"{self.username} ({self.role})"
