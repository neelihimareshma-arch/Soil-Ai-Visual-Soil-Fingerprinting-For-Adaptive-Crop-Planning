"""
Centralized Soil Profiles, Crop Priors, and Class Name Normalization for /ml.
Supports dynamic admin-editable overrides saved in media/models/soil_mappings.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CUSTOM_MAPPINGS_PATH = PROJECT_ROOT / "media" / "models" / "soil_mappings.json"

IMAGE_TO_CROP_SOIL = {
    "Alluvial": "Alluvial",
    "Alluvial_Soil": "Alluvial",
    "Arid": "Sandy",
    "Arid_Soil": "Sandy",
    "Sandy": "Sandy",
    "Sandy_Soil": "Sandy",
    "Black": "Black",
    "Black_Soil": "Black",
    "Clay": "Clay",
    "Clay_Soil": "Clay",
    "Laterite": "Red",
    "Laterite_Soil": "Red",
    "Mountain": "Loamy",
    "Mountain_Soil": "Loamy",
    "Loamy": "Loamy",
    "Loamy_Soil": "Loamy",
    "Red": "Red",
    "Red_Soil": "Red",
    "Yellow": "Clay",
    "Yellow_Soil": "Clay",
}

DEFAULT_SOIL_PROFILE = {
    "nitrogen": 75.0,
    "phosphorus": 42.0,
    "potassium": 45.0,
    "ph": 6.6,
    "temperature": 26.5,
    "rainfall": 100.0,
    "characteristics": "General mineral topsoil; confirm pH and organic carbon with a periodic lab check.",
}

SOIL_PROFILES = {
    "Alluvial": {
        "nitrogen": 95.0, "phosphorus": 45.0, "potassium": 48.0,
        "ph": 6.6, "temperature": 26.0, "rainfall": 135.0,
        "characteristics": "Fertile riverine silt-loam rich in potash and lime; excellent water-holding capacity.",
    },
    "Black": {
        "nitrogen": 72.0, "phosphorus": 38.0, "potassium": 46.0,
        "ph": 7.4, "temperature": 28.0, "rainfall": 78.0,
        "characteristics": "Deep clay-rich vertisol with high moisture retention and calcium carbonate content.",
    },
    "Clay": {
        "nitrogen": 98.0, "phosphorus": 48.0, "potassium": 49.0,
        "ph": 6.5, "temperature": 25.0, "rainfall": 155.0,
        "characteristics": "Fine-textured, slow-draining soil with strong nutrient retention.",
    },
    "Loamy": {
        "nitrogen": 82.0, "phosphorus": 46.0, "potassium": 52.0,
        "ph": 6.6, "temperature": 25.0, "rainfall": 105.0,
        "characteristics": "Balanced sand-silt-clay mixture providing ideal aeration, drainage, and fertility.",
    },
    "Red": {
        "nitrogen": 58.0, "phosphorus": 41.0, "potassium": 43.0,
        "ph": 6.4, "temperature": 28.5, "rainfall": 72.0,
        "characteristics": "Iron-oxide rich porous soil; responds strongly to organic matter and balanced NPK.",
    },
    "Laterite": {
        "nitrogen": 52.0, "phosphorus": 35.0, "potassium": 38.0,
        "ph": 5.8, "temperature": 27.5, "rainfall": 145.0,
        "characteristics": "Weathered iron- and aluminum-rich acidic tropical soil; benefits from organic mulch and lime.",
    },
    "Sandy": {
        "nitrogen": 44.0, "phosphorus": 36.0, "potassium": 38.0,
        "ph": 6.7, "temperature": 29.5, "rainfall": 56.0,
        "characteristics": "Coarse, fast-draining soil requiring split nutrient doses and frequent light irrigation.",
    },
    "Arid": {
        "nitrogen": 40.0, "phosphorus": 32.0, "potassium": 36.0,
        "ph": 7.6, "temperature": 31.0, "rainfall": 45.0,
        "characteristics": "Dry sandy-mineral soil with low organic carbon; best paired with drought-hardy crops and drip irrigation.",
    },
    "Mountain": {
        "nitrogen": 78.0, "phosphorus": 44.0, "potassium": 47.0,
        "ph": 6.1, "temperature": 20.0, "rainfall": 130.0,
        "characteristics": "Humus-rich upland loam with good drainage; suited to temperate and cool-season crops.",
    },
    "Yellow": {
        "nitrogen": 68.0, "phosphorus": 40.0, "potassium": 44.0,
        "ph": 6.2, "temperature": 26.0, "rainfall": 120.0,
        "characteristics": "Hydrated iron-oxide silty clay soil; responds well to balanced NPK and organic compost.",
    },
}

DEFAULT_CROP_PRIOR = ["Maize", "Wheat", "Groundnut", "Millet"]

SOIL_CROP_PRIOR = {
    "Alluvial": ["Rice", "Wheat", "Sugarcane", "Maize"],
    "Black": ["Cotton", "Sorghum", "Chickpea", "Wheat"],
    "Clay": ["Rice", "Sugarcane", "Wheat"],
    "Loamy": ["Wheat", "Maize", "Tomato", "Sugarcane"],
    "Red": ["Groundnut", "Maize", "Tomato", "Millet"],
    "Laterite": ["Groundnut", "Millet", "Rice", "Maize"],
    "Sandy": ["Millet", "Groundnut", "Sorghum", "Chickpea"],
    "Arid": ["Millet", "Sorghum", "Chickpea"],
    "Mountain": ["Wheat", "Maize", "Tomato"],
    "Yellow": ["Rice", "Maize", "Sugarcane"],
}


def clean_class_name(raw_name: str) -> str:
    """
    Normalize soil class folder names cleanly:
    e.g., 'Black Soil' -> 'Black', 'laterite_soil' -> 'Laterite', 'red clay' -> 'Red_Clay'.
    """
    name = (raw_name or "").strip()
    name = re.sub(r"[\s_-]+soil$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[^A-Za-z0-9\s_-]+", "", name).strip()
    tokens = [t for t in re.split(r"[\s_-]+", name) if t]
    if not tokens:
        return "Unknown"
    return "_".join(t.capitalize() for t in tokens)


def load_custom_mappings() -> dict:
    """Load admin-edited soil mappings from JSON if present."""
    if not CUSTOM_MAPPINGS_PATH.exists():
        return {}
    try:
        with open(CUSTOM_MAPPINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_custom_mappings(mappings: dict) -> None:
    CUSTOM_MAPPINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CUSTOM_MAPPINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(mappings, f, indent=2)


def is_class_mapped(soil_class: str) -> bool:
    """Return True if soil_class has an explicit mapping in built-in config or admin overrides."""
    cleaned = clean_class_name(soil_class)
    custom = load_custom_mappings()
    if soil_class in custom or cleaned in custom:
        return True
    known = {k.lower() for k in IMAGE_TO_CROP_SOIL} | {k.lower() for k in SOIL_PROFILES}
    return soil_class.lower() in known or cleaned.lower() in known


def resolve_crop_soil(soil_class: str) -> str:
    """Resolve a visual soil class to a RandomForest crop_soil category."""
    cleaned = clean_class_name(soil_class)
    custom = load_custom_mappings()
    if soil_class in custom and custom[soil_class].get("crop_soil_type"):
        return custom[soil_class]["crop_soil_type"]
    if cleaned in custom and custom[cleaned].get("crop_soil_type"):
        return custom[cleaned]["crop_soil_type"]

    for candidate in (soil_class.strip(), cleaned):
        if candidate in IMAGE_TO_CROP_SOIL:
            return IMAGE_TO_CROP_SOIL[candidate]
    lower = cleaned.lower()
    for k, v in IMAGE_TO_CROP_SOIL.items():
        if k.lower() == lower or k.lower().replace("_soil", "") in lower:
            return v
    return "Loamy"


def get_soil_profile(soil_class: str) -> dict:
    """Return NPK/pH/climate baseline profile for a soil class, checking admin overrides first."""
    cleaned = clean_class_name(soil_class)
    custom = load_custom_mappings()
    entry = custom.get(soil_class) or custom.get(cleaned)
    if entry:
        return {
            "nitrogen": float(entry.get("nitrogen", DEFAULT_SOIL_PROFILE["nitrogen"])),
            "phosphorus": float(entry.get("phosphorus", DEFAULT_SOIL_PROFILE["phosphorus"])),
            "potassium": float(entry.get("potassium", DEFAULT_SOIL_PROFILE["potassium"])),
            "ph": float(entry.get("ph", DEFAULT_SOIL_PROFILE["ph"])),
            "temperature": float(entry.get("temperature", DEFAULT_SOIL_PROFILE["temperature"])),
            "rainfall": float(entry.get("rainfall", DEFAULT_SOIL_PROFILE["rainfall"])),
            "characteristics": entry.get("characteristics") or DEFAULT_SOIL_PROFILE["characteristics"],
        }

    crop_soil = resolve_crop_soil(cleaned)
    if cleaned in SOIL_PROFILES:
        return SOIL_PROFILES[cleaned].copy()
    if crop_soil in SOIL_PROFILES:
        return SOIL_PROFILES[crop_soil].copy()
    return DEFAULT_SOIL_PROFILE.copy()


def get_crop_priors(soil_class: str) -> list[str]:
    """Return ordered list of preferred crops for a visual soil class."""
    cleaned = clean_class_name(soil_class)
    custom = load_custom_mappings()
    entry = custom.get(soil_class) or custom.get(cleaned)
    if entry and entry.get("crop_priors"):
        return list(entry["crop_priors"])
    if cleaned in SOIL_CROP_PRIOR:
        return list(SOIL_CROP_PRIOR[cleaned])
    crop_soil = resolve_crop_soil(cleaned)
    return list(SOIL_CROP_PRIOR.get(crop_soil, DEFAULT_CROP_PRIOR))
