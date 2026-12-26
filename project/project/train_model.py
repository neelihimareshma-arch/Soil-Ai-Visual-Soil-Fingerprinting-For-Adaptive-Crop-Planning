"""
CLI entrypoint for training SoilPrint ML models.
Delegates all ML training and inference to the ./ml package.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ml.predict import (
    DEFAULT_CROP_CSV,
    DEFAULT_MODELS_DIR,
    DEFAULT_SOIL_DIR,
    predict_image,
    recommend_crops,
    train_all_models,
)

__all__ = ["train_all_models", "predict_image", "recommend_crops"]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train SoilPrint ML models.")
    parser.add_argument("--epochs", type=int, default=8, help="MobileNetV2 epochs.")
    parser.add_argument("--soil-dir", type=Path, default=DEFAULT_SOIL_DIR)
    parser.add_argument("--crop-csv", type=Path, default=DEFAULT_CROP_CSV)
    parser.add_argument("--models-dir", type=Path, default=DEFAULT_MODELS_DIR)
    args = parser.parse_args()

    metrics = train_all_models(
        soil_dir=args.soil_dir,
        crop_csv=args.crop_csv,
        models_dir=args.models_dir,
        epochs=args.epochs,
    )
    print("\nTraining complete! Summary:")
    print(
        json.dumps(
            {
                "soil_test_accuracy": metrics["soil_test_accuracy"],
                "crop_test_accuracy": metrics["crop_test_accuracy"],
                "weights_source": metrics["weights_source"],
                "classes": metrics["class_names"],
            },
            indent=2,
        )
    )
