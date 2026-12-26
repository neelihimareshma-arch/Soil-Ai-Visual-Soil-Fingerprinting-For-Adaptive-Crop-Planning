"""Compatibility re-export; all feature extraction lives in ml/features.py."""
from ml.features import (  # noqa: F401
    CROP_ADVISORY,
    IMAGE_TO_CROP_SOIL,
    SOIL_PROFILES,
    estimate_params_from_soil_and_fingerprint,
    extract_visual_fingerprint,
    format_soil_display_name,
    get_crop_advice,
    map_soil_class_to_crop_soil,
)
