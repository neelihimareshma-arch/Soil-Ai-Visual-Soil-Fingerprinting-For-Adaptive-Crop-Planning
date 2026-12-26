"""
ML Inference & Startup Model Cache for SoilPrint.
Provides:
- ModelCache (loaded once at startup and thread-safe)
- predict_image(path, ...)
- recommend_crops(soil_type, nitrogen, phosphorus, potassium, ph, rainfall, temperature, ...)
- train_all_models(...)
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Callable, Optional

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

import cv2
import joblib
import numpy as np

from .config import get_crop_priors
from .data_loader import IMG_SIZE
from .features import (
    estimate_params_from_soil_and_fingerprint,
    extract_visual_fingerprint,
    format_soil_display_name,
    get_crop_advice,
    map_soil_class_to_crop_soil,
    summarize_cnn_embedding,
)
from .train_crop_model import train_crop_recommender
from .train_soil_model import train_soil_classifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = PROJECT_ROOT / "media" / "models"
DEFAULT_SOIL_DIR = PROJECT_ROOT / "dataset" / "soil"
DEFAULT_CROP_CSV = PROJECT_ROOT / "dataset" / "crop_recommendation.csv"


class ModelCache:
    """Thread-safe singleton cache for MobileNetV2 soil classifier + RandomForest crop recommender."""

    def __init__(self):
        self._lock = threading.Lock()
        self._loaded = False
        self.models_dir: Path = DEFAULT_MODELS_DIR
        self.soil_model = None
        self.embedding_model = None
        self.class_names: list[str] = []
        self.crop_model = None
        self.encoders: dict = {}

    def ensure_loaded(self, models_dir: Path | None = None, silent: bool = False) -> bool:
        with self._lock:
            target = Path(models_dir) if models_dir else self.models_dir
            if self._loaded and target == self.models_dir:
                return True
            return self._load_locked(target, silent=silent)

    def reload(self, models_dir: Path | None = None) -> bool:
        with self._lock:
            target = Path(models_dir) if models_dir else DEFAULT_MODELS_DIR
            self._loaded = False
            return self._load_locked(target, silent=False)

    def _load_locked(self, target_dir: Path, silent: bool = False) -> bool:
        soil_h5 = target_dir / "soil_model.h5"
        cls_json = target_dir / "class_names.json"
        crop_pkl = target_dir / "crop_model.pkl"
        enc_pkl = target_dir / "encoders.pkl"

        if not (soil_h5.exists() and cls_json.exists() and crop_pkl.exists() and enc_pkl.exists()):
            if not silent:
                raise FileNotFoundError(
                    f"Trained model artifacts not found in {target_dir}. Run `python manage.py train_models` first."
                )
            return False

        from tensorflow import keras

        self.models_dir = target_dir
        self.soil_model = keras.models.load_model(str(soil_h5), compile=False)
        emb_layer = self.soil_model.get_layer("cnn_embedding")
        self.embedding_model = keras.Model(inputs=self.soil_model.input, outputs=emb_layer.output)
        with open(cls_json, "r", encoding="utf-8") as f:
            self.class_names = json.load(f)
        self.crop_model = joblib.load(crop_pkl)
        self.encoders = joblib.load(enc_pkl)
        self._loaded = True
        return True

    @property
    def is_ready(self) -> bool:
        return self._loaded


model_cache = ModelCache()


def clear_cache() -> None:
    """Clear the cached models so the next prediction loads the newly activated version."""
    with model_cache._lock:
        model_cache._loaded = False
        model_cache.soil_model = None
        model_cache.embedding_model = None
        model_cache.class_names = []
        model_cache.crop_model = None
        model_cache.encoders = {}


def recommend_crops(
    soil_type: str,
    nitrogen: float,
    phosphorus: float,
    potassium: float,
    ph: float,
    rainfall: float,
    temperature: float,
    models_dir: Path | None = None,
) -> dict:
    """Recommend top 3 crops + agronomic advice from soil type and NPK/climate inputs."""
    if not model_cache.ensure_loaded(models_dir=models_dir, silent=True):
        raise RuntimeError("ML models are not loaded. Run `python manage.py train_models` first.")

    crop_soil = map_soil_class_to_crop_soil(soil_type)
    soil_encoder = model_cache.encoders["soil_encoder"]
    crop_encoder = model_cache.encoders["crop_encoder"]

    if crop_soil not in soil_encoder.classes_:
        soil_enc = soil_encoder.transform([soil_encoder.classes_[0]])[0]
    else:
        soil_enc = soil_encoder.transform([crop_soil])[0]

    X = np.array([[soil_enc, nitrogen, phosphorus, potassium, ph, rainfall, temperature]], dtype=float)
    probs = model_cache.crop_model.predict_proba(X)[0]
    top3_idx = np.argsort(-probs)[:3]

    top_3 = []
    for idx in top3_idx:
        crop_name = str(crop_encoder.inverse_transform([idx])[0])
        score = round(float(probs[idx]) * 100.0, 1)
        advice = get_crop_advice(crop_name, crop_soil, ph)
        top_3.append({
            "crop": crop_name,
            "score": score,
            "fertilizer": advice["fertilizer"],
            "irrigation": advice["irrigation"],
            "season": advice["season"],
            "soil_notes": advice["soil_notes"],
        })

    return {
        "soil_type": format_soil_display_name(soil_type),
        "crop_soil_type": crop_soil,
        "recommended_crop": top_3[0]["crop"],
        "top_3_crops": top_3,
        "advisory": {
            "fertilizer": top_3[0]["fertilizer"],
            "irrigation": top_3[0]["irrigation"],
            "season": top_3[0]["season"],
            "soil_notes": top_3[0]["soil_notes"],
        },
    }


def predict_image(
    path: str | Path,
    models_dir: Path | None = None,
    overrides: dict | None = None,
) -> dict:
    """
    End-to-end soil image prediction:
    1. Loads and resizes image (224x224).
    2. Extracts visual fingerprint (dominant colors, HSV hist, GLCM, LBP) + CNN embedding.
    3. Classifies soil type with MobileNetV2.
    4. Recommends top 3 crops using RandomForest + agronomic advisory.
    """
    if not model_cache.ensure_loaded(models_dir=models_dir, silent=True):
        raise RuntimeError("ML models are not loaded. Run `python manage.py train_models` first.")

    img_path = Path(path)
    bgr = cv2.imread(str(img_path))
    if bgr is None:
        raise ValueError(f"Could not read image at {img_path}")

    rgb = cv2.cvtColor(cv2.resize(bgr, IMG_SIZE, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
    batch = np.expand_dims(rgb.astype(np.float32), axis=0)

    with model_cache._lock:
        probs = model_cache.soil_model.predict(batch, verbose=0)[0]
        cnn_vec = model_cache.embedding_model.predict(batch, verbose=0)[0]
        class_names = list(model_cache.class_names)

    top_idx = int(np.argmax(probs))
    raw_class = class_names[top_idx]
    confidence = round(float(probs[top_idx]) * 100.0, 2)

    fingerprint = extract_visual_fingerprint(bgr)
    fingerprint["cnn_embedding"] = summarize_cnn_embedding(cnn_vec)
    fingerprint["class_probabilities"] = {
        format_soil_display_name(name): round(float(p) * 100.0, 2)
        for name, p in zip(class_names, probs)
    }

    crop_soil = map_soil_class_to_crop_soil(raw_class)
    params = estimate_params_from_soil_and_fingerprint(raw_class, fingerprint)
    if overrides:
        for k in ("nitrogen", "phosphorus", "potassium", "ph", "rainfall", "temperature"):
            if overrides.get(k) not in (None, ""):
                params[k] = float(overrides[k])

    crop_res = recommend_crops(
        soil_type=crop_soil,
        nitrogen=params["nitrogen"],
        phosphorus=params["phosphorus"],
        potassium=params["potassium"],
        ph=params["ph"],
        rainfall=params["rainfall"],
        temperature=params["temperature"],
        models_dir=models_dir,
    )

    # Blend SOIL_CROP_PRIOR softly into top crop ranking if a soil prior crop isn't penalized
    priors = get_crop_priors(raw_class)
    if priors and crop_res.get("top_3_crops"):
        for item in crop_res["top_3_crops"]:
            if item["crop"] in priors:
                item["prior_match"] = True

    return {
        "soil_class": raw_class,
        "soil_type": format_soil_display_name(raw_class),
        "crop_soil_type": crop_soil,
        "confidence": confidence,
        "class_probabilities": fingerprint["class_probabilities"],
        "params": params,
        "estimated_parameters": params,
        "fingerprint": fingerprint,
        "recommended_crop": crop_res["recommended_crop"],
        "top_3_crops": crop_res["top_3_crops"],
        "advisory": crop_res["advisory"],
    }


def train_all_models(
    soil_dir: Path = DEFAULT_SOIL_DIR,
    crop_csv: Path = DEFAULT_CROP_CSV,
    models_dir: Path = DEFAULT_MODELS_DIR,
    epochs: int = 8,
    progress_cb: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Run full soil + crop model training and save artifacts + metrics."""
    soil_metrics = train_soil_classifier(
        soil_dir=soil_dir,
        models_dir=models_dir,
        epochs=epochs,
        progress_cb=progress_cb,
    )
    if progress_cb:
        progress_cb({"stage": "training_crop_rf", "epoch": epochs, "total_epochs": epochs})

    crop_metrics = train_crop_recommender(crop_csv=crop_csv, models_dir=models_dir)
    combined = {**soil_metrics, **crop_metrics}
    with open(Path(models_dir) / "training_metrics.json", "w", encoding="utf-8") as f:
        json.dump(combined, f, indent=2)
    if progress_cb:
        progress_cb({"stage": "completed", "metrics": combined})
    return combined
