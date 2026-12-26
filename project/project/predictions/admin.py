from django.contrib import admin
from .models import SoilPrediction


@admin.register(SoilPrediction)
class SoilPredictionAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "mode", "soil_type", "recommended_crop", "confidence", "created_at")
    list_filter = ("mode", "soil_type")
    search_fields = ("user__username", "soil_type", "recommended_crop")
