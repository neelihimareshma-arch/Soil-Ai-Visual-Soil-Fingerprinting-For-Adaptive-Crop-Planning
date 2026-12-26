"""
Dynamic Gemini-powered crop advisory service for SoilPrint AI.
- Keeps ml/features.py CROP_ADVISORY and get_crop_advice untouched as the instant default and fallback.
- Generates structured JSON advice using Gemini response_mime_type="application/json" + response_schema.
- Validates and sanitizes every field (length limits + HTML stripping).
- Stores generated advice inside SoilPrediction.advisory["ai_by_language"][lang] so it is
  generated only once per (prediction, language) and reused in detail, history, admin logs, and PDF.
- Enforces a per-user rate limit (10 requests/minute).
"""

from __future__ import annotations

import html
import json
import logging
import re

from django.core.cache import cache
from django.utils import timezone
from django.utils.html import strip_tags
from pydantic import BaseModel, Field

from assistant.llm_service import LANGUAGE_NAMES, generate_structured_json_with_gemini
from ml.features import CROP_ADVISORY

logger = logging.getLogger(__name__)

AI_ADVICE_LABEL = "AI-generated advice"
AI_ADVICE_UNAVAILABLE_NOTE = "AI advice unavailable, showing standard advisory"
AI_ADVICE_DISCLAIMER = "Advisory only. Confirm doses with your local agriculture officer."

RATE_LIMIT_MAX_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60

FIELD_LIMITS = {
    "fertilizer_plan": 500,
    "irrigation_schedule": 400,
    "sowing_window": 300,
    "pest_and_disease": 450,
    "soil_improvement_tip": 350,
    "safety_note": 240,
}

CROP_NOTE_LIMITS = {
    "crop": 64,
    "fertilizer": 320,
    "irrigation": 280,
    "season": 200,
    "pest_watch": 260,
}


class CropAdvisoryItemSchema(BaseModel):
    crop: str = Field(description="Recommended crop name")
    fertilizer: str = Field(description="Typical fertilizer dose ranges and split schedule")
    irrigation: str = Field(description="Practical irrigation schedule")
    season: str = Field(description="Sowing window and season")
    pest_watch: str = Field(description="Top pest and disease watch points")


class DynamicCropAdvisorySchema(BaseModel):
    fertilizer_plan: str = Field(description="Typical fertilizer dose ranges and split schedule")
    irrigation_schedule: str = Field(description="Practical irrigation schedule")
    sowing_window: str = Field(description="Sowing window and season")
    pest_and_disease: str = Field(description="Top pest and disease watch points")
    soil_improvement_tip: str = Field(description="One practical soil-improvement tip for this soil type")
    safety_note: str = Field(description="One-line safety reminder noting ranges depend on local conditions")
    crop_notes: list[CropAdvisoryItemSchema] = Field(
        default_factory=list,
        description="Concise advice for each recommended crop",
    )


def normalize_language(language: str | None) -> str:
    raw = (language or "en-US").strip()
    return raw if raw in LANGUAGE_NAMES else "en-US"


def is_crop_in_static_advisory(crop_name: str) -> bool:
    key = (crop_name or "").strip().lower()
    if not key:
        return False
    return any(k.lower() == key for k in CROP_ADVISORY)


def sanitize_plain_text(value, max_len: int) -> str:
    if value is None:
        return ""
    text = str(value)
    text = html.unescape(text)
    text = strip_tags(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def get_stored_ai_advisory(prediction, language: str | None = None) -> dict | None:
    """Return stored AI advisory dict for prediction (either specific language or latest stored)."""
    adv = getattr(prediction, "advisory", None) or {}
    if not isinstance(adv, dict):
        return None
    by_lang = adv.get("ai_by_language")
    if not isinstance(by_lang, dict) or not by_lang:
        return None

    if language:
        lang = normalize_language(language)
        entry = by_lang.get(lang)
        return entry if isinstance(entry, dict) else None

    latest_lang = adv.get("ai_latest_language")
    if latest_lang and isinstance(by_lang.get(latest_lang), dict):
        return by_lang[latest_lang]

    for entry in by_lang.values():
        if isinstance(entry, dict):
            return entry
    return None


def _fetch_thingspeak_context(user) -> dict | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    try:
        from thingspeak.service import get_farmer_sensor_payload

        sp = get_farmer_sensor_payload(user, results=5)
        latest = sp.get("latest") or {}
        if sp.get("ok") and latest:
            return {
                "channel_name": sp.get("channel_name") or "ThingSpeak",
                "status_label": sp.get("status_label") or "",
                "last_updated": sp.get("last_updated_display") or "",
                **latest,
            }
    except Exception as exc:
        logger.debug("Skipping ThingSpeak sensor context for advisory: %s", exc)
    return None


def build_dynamic_advisory_prompt(
    prediction,
    language: str = "en-US",
    sensor_data: dict | None = None,
) -> str:
    """Build structured advisory prompt using only real prediction + sensor + static advisory values."""
    lang = normalize_language(language)
    lang_name = LANGUAGE_NAMES.get(lang, "English")

    adv = getattr(prediction, "advisory", None) or {}
    top_crops = getattr(prediction, "top_crops", None) or []
    crop_list_str = ", ".join(
        f"{c.get('crop')} ({c.get('score')}%, season: {c.get('season') or 'N/A'})"
        for c in top_crops[:3]
        if c.get("crop")
    ) or getattr(prediction, "recommended_crop", "")

    season = (
        adv.get("season")
        or (top_crops[0].get("season") if top_crops and isinstance(top_crops[0], dict) else "")
        or "Not specified"
    )
    humidity_val = (
        f"{sensor_data.get('humidity')}%"
        if sensor_data and sensor_data.get("humidity") is not None
        else "Not measured"
    )

    lines = [
        "You are SoilPrint AI, a practical agricultural advisor.",
        f"Generate a short, practical, structured JSON advisory in {lang_name}.",
        "Rules:",
        "- Return valid JSON matching the requested schema.",
        "- Use plain text only inside every JSON string (no HTML tags, no Markdown).",
        "- Give typical dose ranges (not exact guarantees) and explicitly note when recommendations depend on local soil/weather conditions or variety.",
        "- Include concise per-crop guidance in crop_notes for each recommended crop listed below.",
        "",
        "Real Field & Prediction Values:",
        f"- Primary Crop: {prediction.recommended_crop}",
        f"- All Recommended Crops: {crop_list_str}",
        f"- Soil Type: {prediction.soil_type} (Group: {prediction.crop_soil_type}, Confidence: {float(prediction.confidence):.1f}%)",
        f"- Nitrogen (N): {float(prediction.nitrogen):.1f} kg/ha",
        f"- Phosphorus (P): {float(prediction.phosphorus):.1f} kg/ha",
        f"- Potassium (K): {float(prediction.potassium):.1f} kg/ha",
        f"- Soil pH: {float(prediction.ph):.2f}",
        f"- Temperature: {float(prediction.temperature):.1f} C",
        f"- Humidity: {humidity_val}",
        f"- Rainfall: {float(prediction.rainfall):.1f} mm",
        f"- Season: {season}",
    ]

    if sensor_data:
        lines.append(
            f"- Live ThingSpeak Sensors ({sensor_data.get('channel_name')} - {sensor_data.get('status_label')}): "
            f"Moisture={sensor_data.get('soil_moisture')}%, Temp={sensor_data.get('temperature')} C, "
            f"Humidity={sensor_data.get('humidity')}%, pH={sensor_data.get('ph')}, "
            f"N={sensor_data.get('N')}, P={sensor_data.get('P')}, K={sensor_data.get('K')}, Rainfall={sensor_data.get('rainfall')} mm"
        )

    static_ref = []
    for k, label in (
        ("fertilizer", "Fertilizer"),
        ("irrigation", "Irrigation"),
        ("season", "Season"),
        ("soil_notes", "Soil Notes"),
    ):
        if adv.get(k):
            static_ref.append(f"  {label}: {adv[k]}")
    if static_ref:
        lines.append("- Static Advisory Baseline:")
        lines.extend(static_ref)

    return "\n".join(lines)


def parse_and_validate_ai_json(raw_text: str, expected_crops: list[str] | None = None) -> dict:
    """Parse JSON from Gemini, validate required fields, strip HTML, and enforce length limits."""
    raw = (raw_text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()

    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid JSON returned by Gemini: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("AI advisory JSON root must be an object.")

    cleaned: dict = {}
    for field, max_len in FIELD_LIMITS.items():
        val = sanitize_plain_text(parsed.get(field), max_len)
        if not val:
            raise ValueError(f"Missing or empty required AI advisory field: {field}")
        cleaned[field] = val

    raw_notes = parsed.get("crop_notes")
    validated_notes: list[dict] = []
    if isinstance(raw_notes, list):
        for item in raw_notes[:3]:
            if not isinstance(item, dict):
                continue
            note = {
                k: sanitize_plain_text(item.get(k), lim)
                for k, lim in CROP_NOTE_LIMITS.items()
            }
            if note["crop"] and (note["fertilizer"] or note["irrigation"] or note["season"] or note["pest_watch"]):
                validated_notes.append(note)

    if not validated_notes and expected_crops:
        validated_notes = [
            {
                "crop": sanitize_plain_text(expected_crops[0], CROP_NOTE_LIMITS["crop"]),
                "fertilizer": sanitize_plain_text(cleaned["fertilizer_plan"], CROP_NOTE_LIMITS["fertilizer"]),
                "irrigation": sanitize_plain_text(cleaned["irrigation_schedule"], CROP_NOTE_LIMITS["irrigation"]),
                "season": sanitize_plain_text(cleaned["sowing_window"], CROP_NOTE_LIMITS["season"]),
                "pest_watch": sanitize_plain_text(cleaned["pest_and_disease"], CROP_NOTE_LIMITS["pest_watch"]),
            }
        ]

    cleaned["crop_notes"] = validated_notes
    return cleaned


def _check_and_increment_rate_limit(user_id: int | None) -> bool:
    """Return True if under per-user rate limit (10 req/min), False if exceeded."""
    if not user_id:
        return True
    key = f"soilprint:ai_advisory_rl:{user_id}"
    count = cache.get(key)
    if count is None:
        cache.set(key, 1, RATE_LIMIT_WINDOW_SECONDS)
        return True
    if int(count) >= RATE_LIMIT_MAX_REQUESTS:
        return False
    try:
        cache.incr(key)
    except Exception:
        cache.set(key, int(count) + 1, RATE_LIMIT_WINDOW_SECONDS)
    return True


def _build_static_payload(prediction, language: str, error_code: str | None = None, note: str = "") -> dict:
    adv = getattr(prediction, "advisory", None) or {}
    return {
        "ok": True,
        "is_ai": False,
        "cached": False,
        "language": language,
        "language_name": LANGUAGE_NAMES.get(language, "English"),
        "label": note or AI_ADVICE_UNAVAILABLE_NOTE,
        "disclaimer": AI_ADVICE_DISCLAIMER,
        "advisory": None,
        "static_advisory": {
            "fertilizer": adv.get("fertilizer") or "N/A",
            "irrigation": adv.get("irrigation") or "N/A",
            "season": adv.get("season") or "N/A",
            "soil_notes": adv.get("soil_notes") or "",
        },
        "error_code": error_code,
    }


def get_or_generate_dynamic_advisory(
    prediction,
    user=None,
    language: str = "en-US",
    force_regenerate: bool = False,
) -> dict:
    """
    Return stored AI advisory for (prediction, language) if present; otherwise call Gemini
    once, validate JSON, persist in prediction.advisory, and return it.
    Falls back cleanly to static advisory on any error or rate limit.
    """
    lang = normalize_language(language)

    if not force_regenerate:
        stored = get_stored_ai_advisory(prediction, language=lang)
        if stored:
            return {
                "ok": True,
                "is_ai": True,
                "cached": True,
                "language": lang,
                "language_name": LANGUAGE_NAMES.get(lang, "English"),
                "label": AI_ADVICE_LABEL,
                "disclaimer": AI_ADVICE_DISCLAIMER,
                "advisory": stored,
                "static_advisory": _build_static_payload(prediction, lang)["static_advisory"],
                "error_code": None,
            }

    rl_user_id = getattr(user, "id", None) or getattr(prediction, "user_id", None)
    if not _check_and_increment_rate_limit(rl_user_id):
        return _build_static_payload(
            prediction,
            lang,
            error_code="rate_limited",
            note="Rate limit exceeded (10/min). Showing standard advisory.",
        )

    sensor_user = prediction.user or user
    sensor_data = _fetch_thingspeak_context(sensor_user)
    prompt = build_dynamic_advisory_prompt(prediction, language=lang, sensor_data=sensor_data)

    raw_text, _mode, model_used, err_code = generate_structured_json_with_gemini(
        prompt,
        response_schema=DynamicCropAdvisorySchema,
    )
    if err_code or not raw_text:
        return _build_static_payload(prediction, lang, error_code=err_code or "unavailable")

    expected_crops = [
        c.get("crop") for c in (getattr(prediction, "top_crops", None) or []) if isinstance(c, dict) and c.get("crop")
    ] or [getattr(prediction, "recommended_crop", "")]

    try:
        validated = parse_and_validate_ai_json(raw_text, expected_crops=expected_crops)
    except ValueError as exc:
        logger.warning("Invalid AI advisory JSON for prediction #%s: %s", prediction.id, exc)
        return _build_static_payload(prediction, lang, error_code="invalid_json")

    entry = {
        **validated,
        "language": lang,
        "language_name": LANGUAGE_NAMES.get(lang, "English"),
        "model": model_used or "",
        "generated_at": timezone.now().isoformat(),
    }

    adv = dict(prediction.advisory or {})
    by_lang = dict(adv.get("ai_by_language") or {})
    by_lang[lang] = entry
    adv["ai_by_language"] = by_lang
    adv["ai_latest_language"] = lang
    prediction.advisory = adv
    prediction.save(update_fields=["advisory"])

    return {
        "ok": True,
        "is_ai": True,
        "cached": False,
        "language": lang,
        "language_name": LANGUAGE_NAMES.get(lang, "English"),
        "label": AI_ADVICE_LABEL,
        "disclaimer": AI_ADVICE_DISCLAIMER,
        "advisory": entry,
        "static_advisory": _build_static_payload(prediction, lang)["static_advisory"],
        "error_code": None,
    }
