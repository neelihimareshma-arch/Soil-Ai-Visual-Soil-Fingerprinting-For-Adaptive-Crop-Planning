"""
Fallback dataset downloader using kagglehub.
Downloads Kaggle Soil Types image dataset and Crop Recommendation dataset
into ./dataset/ if not already present locally.
"""

import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "dataset"
SOIL_IMG_DIR = DATASET_DIR / "soil"
CROP_CSV_PATH = DATASET_DIR / "crop_recommendation.csv"


def ensure_dirs():
    SOIL_IMG_DIR.mkdir(parents=True, exist_ok=True)


def download_soil_images():
    if any(SOIL_IMG_DIR.iterdir()):
        print(f"[OK] Soil image dataset already exists at {SOIL_IMG_DIR}")
        return
    try:
        import kagglehub
        print("Downloading Kaggle Soil Types dataset via kagglehub...")
        path = Path(kagglehub.dataset_download("prasanshasatpathy/soil-types"))
        print(f"Downloaded to: {path}")
        for item in path.rglob("*"):
            if item.is_dir() and any(item.glob("*.jpg")) or any(item.glob("*.png")) or any(item.glob("*.jpeg")):
                target = SOIL_IMG_DIR / item.name.replace(" ", "_")
                if not target.exists():
                    shutil.copytree(item, target)
        print(f"[OK] Soil images staged at {SOIL_IMG_DIR}")
    except Exception as exc:
        print(f"[WARN] Could not download soil images via kagglehub: {exc}")
        print(f"Please place class folders manually inside: {SOIL_IMG_DIR}/<soil_type>/")


def download_crop_csv():
    if CROP_CSV_PATH.exists():
        print(f"[OK] Crop recommendation CSV already exists at {CROP_CSV_PATH}")
        return
    try:
        import kagglehub
        print("Downloading Kaggle Crop Recommendation dataset via kagglehub...")
        path = Path(kagglehub.dataset_download("atharvaingle/crop-recommendation-dataset"))
        csv_files = list(path.rglob("*.csv"))
        if csv_files:
            shutil.copy2(csv_files[0], CROP_CSV_PATH)
            print(f"[OK] Crop CSV saved to {CROP_CSV_PATH}")
        else:
            raise FileNotFoundError("No CSV found in downloaded Kaggle archive.")
    except Exception as exc:
        print(f"[WARN] Could not download crop CSV via kagglehub: {exc}")
        print(f"Please place your CSV at: {CROP_CSV_PATH}")


if __name__ == "__main__":
    ensure_dirs()
    download_soil_images()
    download_crop_csv()
