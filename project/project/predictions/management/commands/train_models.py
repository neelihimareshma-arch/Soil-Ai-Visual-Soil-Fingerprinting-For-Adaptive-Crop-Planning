from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand

from ml.predict import model_cache, train_all_models


class Command(BaseCommand):
    help = "Offline CLI tool to train MobileNetV2 soil classifier and RandomForest crop recommender into media/models/."

    def add_arguments(self, parser):
        parser.add_argument("--epochs", type=int, default=8, help="Number of epochs for MobileNetV2.")
        parser.add_argument("--soil-dir", type=str, default=str(settings.SOIL_DATASET_DIR))
        parser.add_argument("--crop-csv", type=str, default=str(settings.CROP_CSV_PATH))

    def handle(self, *args, **options):
        epochs = max(1, min(30, options["epochs"]))
        soil_dir = Path(options["soil_dir"])
        crop_csv = Path(options["crop_csv"])
        models_dir = Path(settings.MODELS_DIR)

        self.stdout.write(self.style.NOTICE(f"Starting offline /ml training (epochs={epochs})..."))
        metrics = train_all_models(
            soil_dir=soil_dir,
            crop_csv=crop_csv,
            models_dir=models_dir,
            epochs=epochs,
        )
        model_cache.reload(models_dir)
        self.stdout.write(
            self.style.SUCCESS(
                f"Training finished! Soil Acc={metrics['soil_test_accuracy']:.4f}, "
                f"Crop Acc={metrics['crop_test_accuracy']:.4f} (Saved to {models_dir})"
            )
        )
