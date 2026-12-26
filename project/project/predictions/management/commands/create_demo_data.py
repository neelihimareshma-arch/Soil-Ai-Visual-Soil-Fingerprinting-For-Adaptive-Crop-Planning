import json
from django.core.management.base import BaseCommand

from accounts.models import User
from predictions.fingerprint import get_crop_advice
from predictions.models import SoilPrediction


class Command(BaseCommand):
    help = "Seed demo users (admin/admin123, farmer/farmer123) and sample predictions."

    def handle(self, *args, **options):
        admin_user, created = User.objects.get_or_create(
            username="admin",
            defaults={
                "email": "admin@soilprint.local",
                "role": User.Role.ADMIN,
                "is_staff": True,
                "is_superuser": True,
                "first_name": "Agri",
                "last_name": "Admin",
            },
        )
        admin_user.set_password("admin123")
        admin_user.role = User.Role.ADMIN
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.save()
        self.stdout.write(self.style.SUCCESS(f"Admin user ready: admin / admin123 (created={created})"))

        farmer_user, f_created = User.objects.get_or_create(
            username="farmer",
            defaults={
                "email": "farmer@soilprint.local",
                "role": User.Role.FARMER,
                "first_name": "Ramesh",
                "last_name": "Patel",
                "location": "Maharashtra, India",
                "phone": "+91-9876543210",
                "farm_size_acres": 4.5,
            },
        )
        farmer_user.set_password("farmer123")
        farmer_user.role = User.Role.FARMER
        farmer_user.save()
        self.stdout.write(self.style.SUCCESS(f"Farmer user ready: farmer / farmer123 (created={f_created})"))

        # Seed sample predictions if farmer has none
        if not SoilPrediction.objects.filter(user=farmer_user).exists():
            samples = [
                ("Black Soil", "Black", 94.2, 74, 38, 48, 7.2, 95, 29, "Cotton", "IMAGE"),
                ("Alluvial Soil", "Alluvial", 91.5, 108, 46, 52, 6.4, 210, 27, "Rice", "IMAGE"),
                ("Red Soil", "Red", 88.6, 42, 46, 45, 6.5, 76, 28, "Groundnut", "MANUAL"),
                ("Loamy Soil", "Loamy", 96.0, 92, 48, 46, 6.6, 82, 22, "Wheat", "MANUAL"),
            ]
            for soil_disp, crop_soil, conf, n, p, k, ph, rain, temp, crop, mode in samples:
                adv = get_crop_advice(crop, crop_soil, ph)
                SoilPrediction.objects.create(
                    user=farmer_user,
                    mode=mode,
                    soil_type=soil_disp,
                    crop_soil_type=crop_soil,
                    confidence=conf,
                    nitrogen=n,
                    phosphorus=p,
                    potassium=k,
                    ph=ph,
                    rainfall=rain,
                    temperature=temp,
                    recommended_crop=crop,
                    top_crops=[
                        {"crop": crop, "score": conf, **adv},
                        {"crop": "Maize", "score": round(conf * 0.45, 1), **get_crop_advice("Maize", crop_soil, ph)},
                        {"crop": "Sorghum", "score": round(conf * 0.25, 1), **get_crop_advice("Sorghum", crop_soil, ph)},
                    ],
                    advisory=adv,
                )
            self.stdout.write(self.style.SUCCESS("Seeded 4 demo soil predictions for farmer."))
