from django.contrib import admin
from .models import ThingSpeakChannel


@admin.register(ThingSpeakChannel)
class ThingSpeakChannelAdmin(admin.ModelAdmin):
    list_display = ("name", "channel_id", "owner", "is_shared_default", "is_active", "offline_after_minutes", "updated_at")
    list_filter = ("is_active", "is_shared_default")
    search_fields = ("name", "channel_id", "owner__username")
    exclude = ("read_api_key",)
