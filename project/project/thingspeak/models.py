from django.conf import settings
from django.db import models


def default_field_mapping() -> dict:
    return {
        "field1": "soil_moisture",
        "field2": "temperature",
        "field3": "humidity",
        "field4": "ph",
        "field5": "N",
        "field6": "P",
        "field7": "K",
        "field8": "rainfall",
    }


class ThingSpeakChannel(models.Model):
    name = models.CharField(max_length=120)
    channel_id = models.CharField(max_length=32)
    # Stored strictly server-side; never render in browser HTML/JS or API responses.
    read_api_key = models.CharField(max_length=64, blank=True, default="")
    field_mapping = models.JSONField(default=default_field_mapping, blank=True)

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="thingspeak_channels",
        help_text="Assign to a specific farmer, or leave blank and enable 'Shared default'.",
    )
    is_shared_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    offline_after_minutes = models.PositiveIntegerField(default=5)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_shared_default", "-updated_at"]

    def __str__(self) -> str:
        scope = self.owner.username if self.owner else ("Shared Default" if self.is_shared_default else "Unassigned")
        return f"{self.name} (#{self.channel_id} - {scope})"
