"""Dataset loading and stratified splitting utilities for soil images and crop CSV."""

from __future__ import annotations

from pathlib import Path
import cv2
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

IMG_SIZE = (224, 224)
VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_soil_dataset(soil_dir: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Load and resize soil images to 224x224 RGB arrays with integer labels."""
    soil_dir = Path(soil_dir)
    if not soil_dir.exists():
        raise FileNotFoundError(
            f"Soil image dataset directory not found: {soil_dir}. "
            "Place class folders inside dataset/soil_images/<soil_type>/."
        )

    class_dirs = sorted([d for d in soil_dir.iterdir() if d.is_dir()])
    if not class_dirs:
        raise ValueError(f"No soil class subdirectories found in {soil_dir}.")

    images: list[np.ndarray] = []
    labels: list[int] = []
    class_names: list[str] = []

    for cls_dir in class_dirs:
        files = [f for f in cls_dir.iterdir() if f.is_file() and f.suffix.lower() in VALID_EXTS]
        if not files:
            continue
        cls_idx = len(class_names)
        class_names.append(cls_dir.name)
        for img_path in files:
            img = cv2.imread(str(img_path))
            if img is None:
                continue
            img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            img = cv2.resize(img, IMG_SIZE, interpolation=cv2.INTER_AREA)
            images.append(img)
            labels.append(cls_idx)

    if not images:
        raise ValueError(f"No valid images found inside {soil_dir}.")

    return np.array(images, dtype=np.float32), np.array(labels, dtype=np.int32), class_names


def split_soil_dataset(
    X: np.ndarray,
    y: np.ndarray,
    test_val_ratio: float = 0.30,
    seed: int = 42,
):
    """Split dataset into train (70%), val (15%), and test (15%) stratified by class."""
    X_train, X_temp, y_train, y_temp = train_test_split(
        X, y, test_size=test_val_ratio, random_state=seed, stratify=y
    )
    X_val, X_test, y_val, y_test = train_test_split(
        X_temp, y_temp, test_size=0.50, random_state=seed, stratify=y_temp
    )
    return X_train, X_val, X_test, y_train, y_val, y_test


def load_crop_dataset(crop_csv: Path) -> pd.DataFrame:
    """Load and normalize crop recommendation CSV columns."""
    crop_csv = Path(crop_csv)
    if not crop_csv.exists():
        raise FileNotFoundError(f"Crop CSV not found at {crop_csv}.")

    df = pd.read_csv(crop_csv)
    df.columns = [c.strip() for c in df.columns]

    col_map = {}
    for c in df.columns:
        lc = c.lower()
        if lc in ("soil_type", "soil"):
            col_map[c] = "soil_type"
        elif lc in ("nitrogen_n", "n"):
            col_map[c] = "N"
        elif lc in ("phosphorus_p", "p"):
            col_map[c] = "P"
        elif lc in ("potassium_k", "k"):
            col_map[c] = "K"
        elif lc in ("soil_ph", "ph"):
            col_map[c] = "pH"
        elif lc in ("temperature_c", "temperature", "temp"):
            col_map[c] = "temperature"
        elif lc in ("rainfall_mm", "rainfall"):
            col_map[c] = "rainfall"
        elif lc in ("recommended_crop", "label", "crop"):
            col_map[c] = "crop"
    df = df.rename(columns=col_map)

    if "soil_type" not in df.columns:
        df["soil_type"] = "Loamy"

    required_cols = ["soil_type", "N", "P", "K", "pH", "rainfall", "temperature", "crop"]
    return df.dropna(subset=required_cols).copy()
