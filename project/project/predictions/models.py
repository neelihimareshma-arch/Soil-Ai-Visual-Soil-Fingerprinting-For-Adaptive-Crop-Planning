from django.conf import settings
from django.db import models


class SoilPrediction(models.Model):
    class Mode(models.TextChoices):
        MANUAL = "MANUAL", "Manual NPK Prediction"
        IMAGE = "IMAGE", "Visual Soil Detection"
        PHYSICAL = "PHYSICAL", "Physical Sample Upload"
        THINGSPEAK = "THINGSPEAK", "ThingSpeak Sensor Prediction"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="predictions",
        null=True,
        blank=True,
    )
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.IMAGE)
    image = models.ImageField(upload_to="uploads/%Y/%m/%d/", blank=True, null=True)
    collection_method = models.CharField(max_length=32, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    soil_type = models.CharField(max_length=64)
    crop_soil_type = models.CharField(max_length=64, default="Loamy")
    confidence = models.FloatField(default=100.0)

    nitrogen = models.FloatField(default=0.0)
    phosphorus = models.FloatField(default=0.0)
    potassium = models.FloatField(default=0.0)
    ph = models.FloatField(default=6.5)
    rainfall = models.FloatField(default=100.0)
    temperature = models.FloatField(default=25.0)

    recommended_crop = models.CharField(max_length=64)
    top_crops = models.JSONField(default=list, blank=True)
    fingerprint = models.JSONField(default=dict, blank=True)
    advisory = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        owner = self.user.username if self.user else "Admin/Lab"
        return f"{owner} - {self.soil_type} -> {self.recommended_crop}"
