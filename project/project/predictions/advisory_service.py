"""
Optional AI-generated crop advisory for SoilPrint result pages.
- Keeps ml/features.py CROP_ADVISORY untouched as the static fallback.
- Calls Gemini only when the recommended crop is not in CROP_ADVISORY, or when
  explicitly requested by the user ("Get detailed AI advice").
- Reuses assistant.llm_service (keys read from .env at request time).
- Caches successful plain-text responses per (crop, soil_type, language).
"""

from __future__ import annotations

import hashlib
import re

from django.core.cache import cache

from assistant.llm_service import LANGUAGE_NAMES, generate_plain_text_with_gemini
from ml.features import CROP_ADVISORY

AI_ADVICE_CACHE_TTL_SECONDS = 60 * 60 * 24
AI_ADVICE_LABEL = "AI-generated advice"


def is_crop_in_static_advisory(crop_name: str) -> bool:
    """Return True if crop_name exists in ml.features.CROP_ADVISORY (case-insensitive)."""
    key = (crop_name or "").strip().lower()
    if not key:
        return False
    return any(k.lower() == key for k in CROP_ADVISORY)


def build_advice_cache_key(crop_name: str, soil_type: str, language: str) -> str:
    """Build a deterministic cache key scoped by (crop, soil_type, language)."""
    raw = "|".join((
        (crop_name or "").strip().lower(),
        (soil_type or "").strip().lower(),
        (language or "en-US").strip().lower(),
    ))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"soilprint_ai_advice:{digest}"


def _clean_plain_text(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").strip()
    cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-*]\s+", "", cleaned)
    return cleaned.strip()


def _format_static_fallback_text(advisory: dict | None, season: str = "") -> str:
    adv = advisory or {}
    parts = []
    if adv.get("fertilizer"):
        parts.append(f"Fertilizer: {adv['fertilizer']}")
    if adv.get("irrigation"):
        parts.append(f"Irrigation: {adv['irrigation']}")
    resolved_season = adv.get("season") or season
    if resolved_season:
        parts.append(f"Season: {resolved_season}")
    return "\n".join(parts)


def build_ai_advice_prompt(
    *,
    crop_name: str,
    soil_type: str,
    confidence: float,
    nitrogen: float,
    phosphorus: float,
    potassium: float,
    ph: float,
    season: str = "",
    static_advisory: dict | None = None,
    language: str = "en-US",
) -> str:
    """Construct an agronomic advisory prompt using only real prediction and static advisory values."""
    lang_name = LANGUAGE_NAMES.get(language, "English")
    adv = static_advisory or {}
    resolved_season = (season or adv.get("season") or "").strip()

    lines = [
        "You are an agronomist for SoilPrint AI.",
        f"Provide short, practical fertilizer, irrigation, and season advice in {lang_name} as plain text only (no Markdown, no asterisks, no bullet symbols).",
        f"Crop: {crop_name}",
        f"Soil Type: {soil_type}",
        f"Confidence: {float(confidence):.1f}%",
        f"N: {float(nitrogen):.1f} kg/ha, P: {float(phosphorus):.1f} kg/ha, K: {float(potassium):.1f} kg/ha, pH: {float(ph):.2f}",
    ]
    if resolved_season:
        lines.append(f"Season: {resolved_season}")

    static_parts = []
    if adv.get("fertilizer"):
        static_parts.append(f"Fertilizer: {adv['fertilizer']}")
    if adv.get("irrigation"):
        static_parts.append(f"Irrigation: {adv['irrigation']}")
    if adv.get("season"):
        static_parts.append(f"Season: {adv['season']}")
    if adv.get("soil_notes"):
        static_parts.append(f"Soil Notes: {adv['soil_notes']}")
    if static_parts:
        lines.append("Static advisory reference:")
        lines.extend(static_parts)

    lines.append("Keep the answer concise (3-5 plain-text sentences covering Fertilizer, Irrigation, and Season).")
    return "\n".join(lines)


def get_ai_crop_advisory(prediction, language: str = "en-US", force_ai: bool = False) -> dict:
    """
    Return AI-generated advisory when crop is missing from CROP_ADVISORY or when force_ai=True.
    Falls back to the static advisory on any API error so advice is always available.
    """
    lang = (language or "en-US").strip() or "en-US"
    crop_name = (getattr(prediction, "recommended_crop", "") or "").strip()
    soil_type = (getattr(prediction, "soil_type", "") or "").strip()
    confidence = float(getattr(prediction, "confidence", 0.0) or 0.0)
    nitrogen = float(getattr(prediction, "nitrogen", 0.0) or 0.0)
    phosphorus = float(getattr(prediction, "phosphorus", 0.0) or 0.0)
    potassium = float(getattr(prediction, "potassium", 0.0) or 0.0)
    ph = float(getattr(prediction, "ph", 6.5) or 6.5)
    static_advisory = getattr(prediction, "advisory", None) or {}
    top_crops = getattr(prediction, "top_crops", None) or []
    season = static_advisory.get("season") or (top_crops[0].get("season") if top_crops else "") or ""

    in_static = is_crop_in_static_advisory(crop_name)
    fallback_text = _format_static_fallback_text(static_advisory, season=season)

    if not force_ai and in_static:
        return {
            "advice_text": fallback_text,
            "is_ai": False,
            "label": "",
            "source": "static",
            "cached": False,
            "in_static_advisory": True,
            "language": lang,
            "fallback_advisory": static_advisory,
            "error_code": None,
        }

    cache_key = build_advice_cache_key(crop_name, soil_type, lang)
    cached_text = cache.get(cache_key)
    if cached_text:
        return {
            "advice_text": cached_text,
            "is_ai": True,
            "label": AI_ADVICE_LABEL,
            "source": "ai",
            "cached": True,
            "in_static_advisory": in_static,
            "language": lang,
            "fallback_advisory": static_advisory,
            "error_code": None,
        }

    prompt = build_ai_advice_prompt(
        crop_name=crop_name,
        soil_type=soil_type,
        confidence=confidence,
        nitrogen=nitrogen,
        phosphorus=phosphorus,
        potassium=potassium,
        ph=ph,
        season=season,
        static_advisory=static_advisory,
        language=lang,
    )
    raw_text, _mode, err_code = generate_plain_text_with_gemini(prompt)
    clean_text = _clean_plain_text(raw_text)

    if clean_text and err_code is None:
        cache.set(cache_key, clean_text, AI_ADVICE_CACHE_TTL_SECONDS)
        return {
            "advice_text": clean_text,
            "is_ai": True,
            "label": AI_ADVICE_LABEL,
            "source": "ai",
            "cached": False,
            "in_static_advisory": in_static,
            "language": lang,
            "fallback_advisory": static_advisory,
            "error_code": None,
        }

    return {
        "advice_text": fallback_text,
        "is_ai": False,
        "label": "Static advisory (AI unavailable)",
        "source": "static",
        "cached": False,
        "in_static_advisory": in_static,
        "language": lang,
        "fallback_advisory": static_advisory,
        "error_code": err_code or "unavailable",
    }
