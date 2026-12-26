"""
Visual Soil Fingerprint Feature Extraction & Agronomic Knowledge Base.
Uses soil profiles & priors from ml/config.py.
"""

from __future__ import annotations

import cv2
import numpy as np
from skimage.feature import graycomatrix, graycoprops, local_binary_pattern

from .config import (
    IMAGE_TO_CROP_SOIL,
    SOIL_CROP_PRIOR,
    SOIL_PROFILES,
    clean_class_name,
    get_crop_priors,
    get_soil_profile,
    resolve_crop_soil,
)

CROP_ADVISORY = {
    "Rice": {
        "fertilizer": "Apply 100-120 kg/ha N in 3 split doses (basal, tillering, panicle initiation), 50 kg/ha P2O5, and 40 kg/ha K2O + Zinc Sulphate 25 kg/ha.",
        "irrigation": "Maintain 2-5 cm standing water during vegetative growth; adopt Alternate Wetting and Drying (AWD) to save 20-25% water; drain 10 days before harvest.",
        "season": "Kharif (June-November); Rabi in southern/eastern irrigated belts.",
    },
    "Wheat": {
        "fertilizer": "Basal dose of 60 kg/ha N, 60 kg/ha P2O5, 40 kg/ha K2O at sowing; top-dress 60 kg/ha N after first Crown Root Initiation (CRI) irrigation.",
        "irrigation": "Critical stages: CRI (21 DAS), tillering (40-45 DAS), jointing, flowering, and milk stage (4-6 irrigations total).",
        "season": "Rabi (November-April).",
    },
    "Maize": {
        "fertilizer": "Apply 120 kg/ha N (1/3 basal, 1/3 knee-high, 1/3 tasseling), 60 kg/ha P2O5, and 40 kg/ha K2O with 10 t/ha FYM.",
        "irrigation": "Irrigate at knee-high, tasseling, silking, and grain-filling stages; avoid waterlogging in early seedling stage.",
        "season": "Kharif (June-September) and Rabi (October-February).",
    },
    "Cotton": {
        "fertilizer": "Apply 80-100 kg/ha N in 3 splits, 40 kg/ha P2O5, 40 kg/ha K2O; foliar spray of 2% DAP or KNO3 during boll formation.",
        "irrigation": "Drip or furrow irrigation at squaring, peak flowering, and boll development; avoid excess moisture at boll opening.",
        "season": "Kharif (April-December).",
    },
    "Sugarcane": {
        "fertilizer": "High nutrient feeder: 250 kg/ha N in 3-4 splits within 120 days, 80 kg/ha P2O5, 100 kg/ha K2O + 25 t/ha compost.",
        "irrigation": "Irrigate every 7-10 days in summer and 15-20 days in winter; drip fertigation boosts yield by 25-30%.",
        "season": "Annual (Spring: Feb-Mar; Adsali: Jul-Aug; Autumn: Oct).",
    },
    "Chickpea": {
        "fertilizer": "Starter dose of 20 kg/ha N, 40-50 kg/ha P2O5, 20 kg/ha K2O + Rhizobium & PSB seed inoculation.",
        "irrigation": "1-2 light irrigations at branching (35 DAS) and pod-filling (65 DAS); excess water causes wilt.",
        "season": "Rabi (October-March).",
    },
    "Groundnut": {
        "fertilizer": "Apply 20 kg/ha N, 40 kg/ha P2O5, 40 kg/ha K2O + Gypsum 400-500 kg/ha at pegging stage for well-filled pods.",
        "irrigation": "Light sprinkler/furrow irrigation at flowering, pegging, and pod development; maintain friable topsoil.",
        "season": "Kharif (June-October) and Summer/Rabi (January-May).",
    },
    "Millet": {
        "fertilizer": "Low-input crop: 40-60 kg/ha N (half basal, half 30 DAS) and 20-30 kg/ha P2O5 + organic compost.",
        "irrigation": "Mostly rainfed; 1-2 supplemental irrigations at boot-leaf and grain-filling during dry spells.",
        "season": "Kharif (June-September) and Summer.",
    },
    "Sorghum": {
        "fertilizer": "Apply 80 kg/ha N (2 splits), 40 kg/ha P2O5, and 40 kg/ha K2O; add FYM 5-8 t/ha in light soils.",
        "irrigation": "Critical stages: pre-flowering (35-40 DAS), flowering, and dough stage; drought tolerant.",
        "season": "Kharif (June-October) and Rabi (September-January).",
    },
    "Tomato": {
        "fertilizer": "Apply 120 kg/ha N, 80 kg/ha P2O5, 80 kg/ha K2O + Calcium & Boron foliar sprays to prevent blossom-end rot.",
        "irrigation": "Frequent light drip irrigation (every 3-4 days in summer) to maintain uniform soil moisture and avoid fruit cracking.",
        "season": "Rabi & Summer (year-round under protected/irrigated cultivation).",
    },
}


def map_soil_class_to_crop_soil(soil_class: str) -> str:
    return resolve_crop_soil(soil_class)


def format_soil_display_name(soil_class: str) -> str:
    cleaned = clean_class_name(soil_class)
    if cleaned.lower().endswith("soil"):
        return cleaned.replace("_", " ").title()
    return f"{cleaned.replace('_', ' ').title()} Soil"


def _describe_rgb(rgb: list[int]) -> str:
    r, g, b = rgb
    brightness = (r + g + b) / 3.0
    if brightness < 65:
        return "Deep Humus / Dark Silt"
    if r > g + 22 and r > b + 28:
        return "Iron Oxide Red"
    if r > 150 and g > 120 and b < 110:
        return "Ochre / Sandy Buff"
    if brightness > 175:
        return "Pale Quartz / Siliceous"
    if abs(r - g) < 18 and abs(g - b) < 18:
        return "Neutral Loam / Clay"
    return "Earthy Mineral Tone"


def extract_visual_fingerprint(image_bgr: np.ndarray) -> dict:
    """Extract dominant colors, HSV histogram, GLCM + LBP texture, and radar indices."""
    resized = cv2.resize(image_bgr, (224, 224), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)

    small_rgb = cv2.resize(rgb, (64, 64), interpolation=cv2.INTER_AREA)
    pixels = small_rgb.reshape((-1, 3)).astype(np.float32)
    k = 5
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(pixels, k, None, criteria, 5, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    order = np.argsort(-counts)
    total_px = float(pixels.shape[0])
    dominant_colors = []
    for idx in order:
        c = [int(round(v)) for v in centers[idx]]
        hex_code = "#{:02x}{:02x}{:02x}".format(c[0], c[1], c[2])
        pct = round(float(counts[idx]) / total_px * 100.0, 1)
        dominant_colors.append({
            "rgb": c,
            "hex": hex_code,
            "percentage": pct,
            "label": _describe_rgb(c),
        })

    h_hist = cv2.calcHist([hsv], [0], None, [12], [0, 180]).flatten()
    s_hist = cv2.calcHist([hsv], [1], None, [8], [0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [8], [0, 256]).flatten()
    h_hist = [round(float(x), 4) for x in (h_hist / (h_hist.sum() + 1e-8))]
    s_hist = [round(float(x), 4) for x in (s_hist / (s_hist.sum() + 1e-8))]
    v_hist = [round(float(x), 4) for x in (v_hist / (v_hist.sum() + 1e-8))]

    mean_h, mean_s, mean_v = [float(np.mean(hsv[:, :, i])) for i in range(3)]
    mean_r, mean_g, mean_b = [float(np.mean(rgb[:, :, i])) for i in range(3)]

    gray_q = (gray // 8).astype(np.uint8)
    glcm = graycomatrix(
        gray_q,
        distances=[1, 2],
        angles=[0, np.pi / 4, np.pi / 2, 3 * np.pi / 4],
        levels=32,
        symmetric=True,
        normed=True,
    )
    glcm_metrics = {
        prop: round(float(np.mean(graycoprops(glcm, prop))), 4)
        for prop in ["contrast", "dissimilarity", "homogeneity", "energy", "correlation", "ASM"]
    }

    lbp = local_binary_pattern(gray, P=8, R=1, method="uniform")
    lbp_hist, _ = np.histogram(lbp.ravel(), bins=10, range=(0, 10), density=True)
    lbp_hist = [round(float(x), 4) for x in lbp_hist]

    albedo = min(100.0, max(5.0, (mean_v / 255.0) * 100.0))
    moisture_retention = min(100.0, max(10.0, (1.0 - mean_v / 255.0) * 65.0 + glcm_metrics["homogeneity"] * 45.0))
    organic_proxy = min(100.0, max(8.0, (1.0 - mean_v / 255.0) * 80.0 + (1.0 - mean_s / 255.0) * 20.0))
    redness_raw = max(0.0, (mean_r - 0.5 * (mean_g + mean_b)))
    iron_oxide = min(100.0, max(5.0, (redness_raw / 60.0) * 100.0))
    coarseness = min(100.0, max(5.0, (glcm_metrics["contrast"] / 25.0) * 100.0))
    mineral_uniformity = min(100.0, max(10.0, glcm_metrics["homogeneity"] * 100.0))

    radar = {
        "labels": [
            "Moisture Retention",
            "Organic Carbon",
            "Iron Oxide Index",
            "Texture Coarseness",
            "Mineral Uniformity",
            "Surface Albedo",
        ],
        "scores": [
            round(moisture_retention, 1),
            round(organic_proxy, 1),
            round(iron_oxide, 1),
            round(coarseness, 1),
            round(mineral_uniformity, 1),
            round(albedo, 1),
        ],
    }

    return {
        "dominant_colors": dominant_colors,
        "hsv_histogram": {
            "hue": h_hist,
            "saturation": s_hist,
            "value": v_hist,
            "means": {"hue": round(mean_h, 2), "saturation": round(mean_s, 2), "value": round(mean_v, 2)},
        },
        "glcm": glcm_metrics,
        "lbp_histogram": lbp_hist,
        "radar": radar,
    }


extract_fingerprint = extract_visual_fingerprint


def summarize_cnn_embedding(cnn_vec: np.ndarray) -> dict:
    return {
        "dim": int(len(cnn_vec)),
        "l2_norm": round(float(np.linalg.norm(cnn_vec)), 4),
        "mean": round(float(np.mean(cnn_vec)), 4),
        "std": round(float(np.std(cnn_vec)), 4),
        "sample_features": [round(float(v), 4) for v in cnn_vec[:12]],
    }


def get_crop_advice(crop_name: str, soil_type: str, ph: float | None = None) -> dict:
    key = crop_name.strip()
    base = CROP_ADVISORY.get(key)
    if base is None:
        for k, v in CROP_ADVISORY.items():
            if k.lower() == key.lower():
                base = v
                break
    if base is None:
        base = {
            "fertilizer": "Apply balanced NPK (60:40:40 kg/ha) supplemented with 5 t/ha well-rotted FYM/compost based on soil test.",
            "irrigation": "Irrigate at critical vegetative and flowering stages; avoid prolonged waterlogging.",
            "season": "Consult local Kharif/Rabi sowing calendar.",
        }

    ph_note = ""
    if ph is not None:
        if ph < 5.8:
            ph_note = f" Soil pH ({ph:.1f}) is acidic — apply agricultural lime (200-300 kg/ha) before sowing."
        elif ph > 7.8:
            ph_note = f" Soil pH ({ph:.1f}) is alkaline — incorporate gypsum and organic compost to improve micronutrient availability."
        else:
            ph_note = f" Soil pH ({ph:.1f}) is within the optimal nutrient uptake window."

    profile = get_soil_profile(soil_type)
    return {
        "fertilizer": base["fertilizer"] + ph_note,
        "irrigation": base["irrigation"],
        "season": base["season"],
        "soil_notes": profile.get("characteristics", ""),
    }


def estimate_params_from_soil_and_fingerprint(soil_class: str, fingerprint: dict) -> dict:
    profile = get_soil_profile(soil_class)
    radar_scores = fingerprint.get("radar", {}).get("scores", [50, 50, 30, 30, 50, 50])
    moisture_idx = radar_scores[0] if len(radar_scores) > 0 else 50.0
    organic_idx = radar_scores[1] if len(radar_scores) > 1 else 50.0
    profile["nitrogen"] = round(profile["nitrogen"] * (0.92 + 0.16 * (organic_idx / 100.0)), 1)
    profile["rainfall"] = round(profile["rainfall"] * (0.90 + 0.20 * (moisture_idx / 100.0)), 1)
    return profile
