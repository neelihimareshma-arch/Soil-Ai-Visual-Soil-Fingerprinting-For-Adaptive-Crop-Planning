from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (
        ("SoilPrint Role & Farm Info", {"fields": ("role", "phone", "location", "farm_size_acres")}),
    )
    list_display = ("username", "email", "role", "is_active", "date_joined")
    list_filter = ("role", "is_active")
