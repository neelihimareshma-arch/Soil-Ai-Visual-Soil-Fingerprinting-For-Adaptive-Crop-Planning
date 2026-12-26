from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        FARMER = "FARMER", "Farmer"

    email = models.EmailField("email address", blank=True, null=True, unique=True)
    role = models.CharField(
        max_length=16,
        choices=Role.choices,
        default=Role.FARMER,
    )
    phone = models.CharField(max_length=20, blank=True, default="")
    location = models.CharField(max_length=120, blank=True, default="")
    farm_size_acres = models.FloatField(default=2.0)

    def save(self, *args, **kwargs):
        if self.email is not None:
            cleaned = self.email.strip().lower()
            self.email = cleaned if cleaned else None
        super().save(*args, **kwargs)

    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Role.ADMIN or self.is_superuser

    @property
    def is_farmer_role(self) -> bool:
        return self.role == self.Role.FARMER

    def __str__(self) -> str:
        return f"{self.username} ({self.get_role_display()})"
