"""
Dynamic Google Gemini AI Voice Assistant Service (google-genai SDK).
- Reads GEMINI_API_KEY (primary), GEMINI_API_KEY_2 (optional backup), and GEMINI_MODEL from .env at request time.
- Supports both Google AI Studio keys ("AIza...") and Vertex AI express-mode keys ("AQ..."),
  with automatic client-mode fallback, backup-key retry on auth/permission/quota errors,
  model discovery when a model is unavailable, and static rule-based offline answers.
- Includes latest Soil Detection context + last 6 chat messages.
- Supports audio transcription fallback when browser SpeechRecognition is unavailable.
"""

from __future__ import annotations

import os
import logging
import hashlib
import re
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Iterator

from django.conf import settings
from dotenv import load_dotenv

from assistant.models import ChatMessage
from assistant.static_answers import generate_static_answer
from predictions.models import SoilPrediction

LANGUAGE_NAMES = {
    "en-US": "English",
    "te-IN": "Telugu",
    "hi-IN": "Hindi",
    "ta-IN": "Tamil",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
    "mr-IN": "Marathi",
    "bn-IN": "Bengali",
}
logger = logging.getLogger(__name__)
_working_mode: str | None = None
_working_model: str | None = None
_working_key_fingerprint: str | None = None
_active_key: ContextVar[str] = ContextVar("soilprint_gemini_key", default="")
_active_key_fingerprint: ContextVar[str | None] = ContextVar("soilprint_gemini_key_fingerprint", default=None)
_active_key_slot: ContextVar[str] = ContextVar("soilprint_gemini_key_slot", default="primary")


def get_env_path() -> Path:
    return Path(settings.BASE_DIR) / ".env"


def _mask_key(key: str) -> str:
    if not key:
        return "(not set)"
    if len(key) <= 6:
        return "*" * len(key)
    return f"{key[:4]}...{key[-2:]}"


def _clean_secret(value: str) -> str:
    return value.strip(" \t\r\n\"'")


def get_gemini_model_name() -> str:
    env_path = get_env_path()
    if env_path.exists():
        load_dotenv(env_path, override=True)
    return _clean_secret(os.getenv("GEMINI_MODEL") or getattr(settings, "GEMINI_MODEL", "") or "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"


def get_gemini_model_status() -> str:
    if _working_key_fingerprint == _active_key_fingerprint.get():
        return _working_model or get_gemini_model_name()
    return get_gemini_model_name()


def get_configured_keys() -> tuple[str, str]:
    """Read primary (GEMINI_API_KEY) and optional backup (GEMINI_API_KEY_2) from .env at request time."""
    env_path = get_env_path()
    if env_path.exists():
        load_dotenv(env_path, override=True)
    primary = _clean_secret(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or os.getenv("LLM_API_KEY") or "")
    backup = _clean_secret(os.getenv("GEMINI_API_KEY_2") or "")
    return primary, backup


def has_configured_gemini_key() -> bool:
    primary, backup = get_configured_keys()
    return bool(primary or backup)


def _build_client_for_key(key: str, mode: str | None = None, slot: str = "primary"):
    """Instantiate a google-genai Client for a specific key and mode."""
    if not key:
        _active_key.set("")
        _active_key_fingerprint.set(None)
        _active_key_slot.set(slot)
        return None, "missing_key", False, "(not set)"

    from google import genai

    _active_key.set(key)
    _active_key_slot.set(slot)
    key_fingerprint = hashlib.sha256(key.encode("utf-8")).hexdigest()
    _active_key_fingerprint.set(key_fingerprint)
    if mode is None:
        if _working_key_fingerprint == key_fingerprint and _working_mode:
            mode = _working_mode
        elif key.startswith("AQ."):
            mode = "vertexai"
        else:
            mode = "ai_studio"
    client_options = {
        "api_key": key,
        "http_options": genai.types.HttpOptions(
            timeout=20000,
            retry_options=genai.types.HttpRetryOptions(attempts=1),
        ),
    }
    if mode == "vertexai":
        client_options["vertexai"] = True
    return genai.Client(**client_options), mode, True, _mask_key(key)


def get_gemini_client(mode: str | None = None):
    """Create a client using the primary key currently configured in the environment."""
    primary, _ = get_configured_keys()
    return _build_client_for_key(primary, mode=mode, slot="primary")


def _status_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if code is None:
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def _safe_exception_text(exc: Exception) -> str:
    text = str(exc)
    for secret in (
        _active_key.get(),
        _clean_secret(os.getenv("GEMINI_API_KEY") or ""),
        _clean_secret(os.getenv("GEMINI_API_KEY_2") or ""),
        _clean_secret(os.getenv("GOOGLE_API_KEY") or ""),
        _clean_secret(os.getenv("LLM_API_KEY") or ""),
    ):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"AIza[0-9A-Za-z_-]{10,}", "[REDACTED]", text)
    text = re.sub(r"AQ\.[0-9A-Za-z._-]{10,}", "[REDACTED]", text)
    return text


def _format_exception(exc: Exception) -> str:
    return f"{type(exc).__name__}: {_safe_exception_text(exc)}"


def _classify_error(exc: Exception) -> tuple[str, str]:
    msg = str(exc).lower()
    status_code = _status_code(exc)
    if "missing_key" in msg or "missing gemini_api_key" in msg:
        return "missing_key", "Missing GEMINI_API_KEY: add your Gemini key to the .env file to enable live AI responses."
    if status_code == 429 or any(t in msg for t in ("429", "quota", "rate limit", "rate_limit", "resource_exhausted")):
        return "quota", "Gemini API quota or rate limit reached. Please wait a moment and try again."
    model_unavailable = any(
        phrase in msg
        for phrase in (
            "model not found",
            "model is not found",
            "model not allowed",
            "model is not allowed",
            "model not supported",
            "model is not supported",
            "model is no longer available",
            "not found for api version",
            "retired",
        )
    )
    if status_code == 404 or any(t in msg for t in ("404", "not_found")):
        return "model_not_found", "Requested Gemini model was not found or is no longer available."
    if any(
        t in msg
        for t in (
            "service_disabled",
            "has not been used in project",
            "api has not been used",
            "is disabled",
            "permission_denied",
            "permission denied",
        )
    ):
        return (
            "permission_denied",
            "Gemini or Vertex AI API is not enabled or permission was denied for this key. Check API access and GEMINI_API_KEY permissions.",
        )
    if status_code in (401, 403) or (
        status_code == 400 and not model_unavailable
    ) or any(t in msg for t in ("api key", "api_key", "unauthenticated", "invalid argument")):
        return "invalid_key", "Gemini API key was rejected (invalid or lacks permissions). Check GEMINI_API_KEY in .env."
    if model_unavailable:
        return "model_not_found", "Requested Gemini model was not found or is no longer available."
    if status_code in (500, 503) or any(t in msg for t in ("503", "500", "unavailable", "high demand")):
        return "busy", "Gemini model is temporarily busy (high demand). Please try again in a few seconds."
    if any(t in msg for t in ("blocked", "safety", "prohibited")):
        return "blocked", "Gemini could not provide a response to that request. Please try rephrasing it."
    if (
        status_code == 504
        or isinstance(exc, TimeoutError)
        or any(t in msg for t in ("504", "deadline_exceeded", "timeout", "timed out"))
    ):
        return "network", "Gemini AI request timed out. Please check your connection and try again."
    return "network", "Could not reach Gemini AI (network offline or timeout). Please check internet access and try again."


def _is_auth_error(exc: Exception) -> bool:
    code, _ = _classify_error(exc)
    return code in ("invalid_key", "permission_denied")


def _is_retryable_model_error(exc: Exception) -> bool:
    code, _ = _classify_error(exc)
    return code == "model_not_found"


def _is_temporary_error(exc: Exception) -> bool:
    code, _ = _classify_error(exc)
    return code in ("quota", "busy") and _status_code(exc) in (429, 500, 503)


def _should_try_backup_key(exc: Exception) -> bool:
    code, _ = _classify_error(exc)
    return code in ("invalid_key", "permission_denied", "quota", "missing_key")


def _is_specialized_non_chat_model(name: str) -> bool:
    low = name.lower()
    return any(
        marker in low
        for marker in ("-image", "imagen", "nano-banana", "lyria", "deep-research", "embedding", "-tts", "robotics", "computer-use")
    )


def _available_generate_models(client, error: Exception | None = None, exclude: str | None = None) -> list[str]:
    models = list(client.models.list())
    supported: list[str] = []
    for model in models:
        actions = getattr(model, "supported_actions", None) or []
        if any("generatecontent" in str(action).replace("_", "").lower() for action in actions):
            name = str(getattr(model, "name", ""))
            if name.startswith("models/"):
                name = name[len("models/"):]
            if name and name not in supported:
                supported.append(name)
    if not supported:
        raise RuntimeError("No available Gemini model supports generateContent.")

    candidates = [name for name in supported if name != exclude]
    if not candidates:
        raise RuntimeError("No alternate Gemini model supports generateContent.")

    general_candidates = [name for name in candidates if not _is_specialized_non_chat_model(name)]
    pool = general_candidates or candidates

    ordered: list[str] = []

    def add_candidate(model_name: str):
        if model_name in pool and model_name not in ordered:
            ordered.append(model_name)

    if error:
        suggested = re.findall(
            r"(?:models/)?(gemini-(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*))",
            str(error),
            re.IGNORECASE,
        )
        for name in reversed(suggested):
            add_candidate(name)

    def model_version(name: str) -> tuple[int, ...]:
        match = re.search(r"gemini-(\d+(?:\.\d+)*)", name.lower())
        return tuple(int(part) for part in match.group(1).split(".")) if match else ()

    def is_preview_or_omni(name: str) -> bool:
        low = name.lower()
        return "preview" in low or "omni" in low or "exp" in low

    flash_models = [name for name in pool if "flash" in name.lower()]
    stable_flash_lite = sorted(
        [name for name in flash_models if "lite" in name.lower() and not is_preview_or_omni(name)],
        key=model_version,
        reverse=True,
    )
    stable_flash = sorted(
        [name for name in flash_models if "lite" not in name.lower() and not is_preview_or_omni(name)],
        key=model_version,
        reverse=True,
    )
    other_flash = sorted(
        [name for name in flash_models if is_preview_or_omni(name)],
        key=model_version,
        reverse=True,
    )
    for group in (stable_flash_lite, stable_flash, other_flash):
        for name in group:
            add_candidate(name)

    for name in pool:
        add_candidate(name)

    return ordered


def _available_generate_model(client, error: Exception | None = None, exclude: str | None = None) -> str:
    return _available_generate_models(client, error=error, exclude=exclude)[0]


def _extract_response_text(resp, strip: bool = True) -> str:
    try:
        text = getattr(resp, "text", None)
    except Exception:
        text = None
    value = text or ""
    return value.strip() if strip else value


def _is_blocked_response(resp) -> bool:
    feedback = getattr(resp, "prompt_feedback", None)
    if getattr(feedback, "block_reason", None):
        return True
    candidates = getattr(resp, "candidates", None) or []
    for cand in candidates:
        reason = str(getattr(cand, "finish_reason", "") or "").upper()
        if any(flag in reason for flag in ("SAFETY", "BLOCKLIST", "PROHIBITED", "RECITATION", "SPII")):
            return True
    return False


def _get_latest_sensor_context(user) -> str:
    try:
        from thingspeak.service import get_farmer_sensor_payload

        sp = get_farmer_sensor_payload(user, results=5)
        latest = sp.get("latest") or {}
        if sp.get("ok") and latest:
            return (
                f"\nLive ThingSpeak Sensors ({sp.get('channel_name')} - {sp.get('status_label')}, updated {sp.get('last_updated_display')}):\n"
                f"- Moisture={latest.get('soil_moisture')}%, Temp={latest.get('temperature')} C, "
                f"Humidity={latest.get('humidity')}%, pH={latest.get('ph')}, "
                f"N={latest.get('N')}, P={latest.get('P')}, K={latest.get('K')}, Rainfall={latest.get('rainfall')} mm"
            )
    except Exception as exc:
        logger.debug("Skipping ThingSpeak sensor context for chat: %s", _format_exception(exc))
    return ""


def build_soil_context(user) -> tuple[str, str]:
    """Gather latest soil detection/prediction context plus live ThingSpeak sensors for the user."""
    sensor_line = _get_latest_sensor_context(user)
    latest_pred = SoilPrediction.objects.filter(user=user).first()
    if not latest_pred:
        base_ctx = "Latest Soil Result: None recorded yet." + sensor_line
        return base_ctx, "Sensors active" if sensor_line else "No soil scan yet"

    fp = latest_pred.fingerprint or {}
    colors = ", ".join(
        f"{c.get('label')} ({c.get('hex')}, {c.get('percentage')}%)"
        for c in (fp.get("dominant_colors") or [])[:4]
    )
    glcm = fp.get("glcm") or {}
    radar = fp.get("radar") or {}
    radar_pairs = ", ".join(
        f"{lbl}: {score}/100"
        for lbl, score in zip(radar.get("labels", []), radar.get("scores", []))
    )
    crops = ", ".join(
        f"{c.get('crop')} ({c.get('score')}%)"
        for c in (latest_pred.top_crops or [])[:3]
    )
    summary = f"{latest_pred.soil_type} -> {latest_pred.recommended_crop} ({latest_pred.confidence:.1f}%)"
    ctx = (
        f"Latest Soil Result (#{latest_pred.id}, mode={latest_pred.mode}):\n"
        f"- Soil Type: {latest_pred.soil_type} (Group: {latest_pred.crop_soil_type}, Confidence: {latest_pred.confidence:.1f}%)\n"
        f"- Nutrients & Climate: N={latest_pred.nitrogen:.1f} kg/ha, P={latest_pred.phosphorus:.1f} kg/ha, "
        f"K={latest_pred.potassium:.1f} kg/ha, pH={latest_pred.ph:.2f}, "
        f"Rainfall={latest_pred.rainfall:.1f} mm, Temperature={latest_pred.temperature:.1f} C\n"
        f"- Recommended Crops: {crops or latest_pred.recommended_crop}\n"
        f"- Visual Fingerprint Colors: {colors or 'N/A'}\n"
        f"- GLCM Texture: {glcm or 'N/A'}\n"
        f"- Fingerprint Radar: {radar_pairs or 'N/A'}"
        f"{sensor_line}"
    )
    return ctx, summary


def build_dynamic_prompt(user, user_message: str, preferred_lang: str = "en-US") -> tuple[str, str, str]:
    soil_ctx, ctx_summary = build_soil_context(user)

    recent_qs = list(ChatMessage.objects.filter(user=user).order_by("-created_at")[:6])
    recent_qs.reverse()
    history_lines = "\n".join(
        f"{'Farmer' if m.sender == ChatMessage.Sender.USER else 'Agronomist'}: {m.message}"
        for m in recent_qs
    ) or "No prior messages."

    lang_name = LANGUAGE_NAMES.get(preferred_lang, "English")

    system_instruction = (
        "You are SoilPrint AI, a live agronomic voice assistant helping farmers with soil health, "
        "crop selection, fertilizer schedules, and irrigation.\n"
        "Rules:\n"
        f"1. Reply in {lang_name} (or if the user clearly wrote in another language among English/Telugu/Hindi/Tamil/Kannada/Malayalam/Marathi/Bengali, match their language).\n"
        "2. Ground every answer in the farmer's latest soil detection, fingerprint features, NPK/pH/climate inputs, "
        "and the recent chat history below.\n"
        "3. Keep answers practical, accurate, and concise (3-5 sentences suitable for voice playback).\n\n"
        f"{soil_ctx}\n\n"
        f"RECENT CHAT HISTORY (last 6 messages):\n{history_lines}"
    )
    return system_instruction, user_message, ctx_summary


def _run_for_key(contents, config, configured_model: str, stream: bool, key_slot: str, explicit_key: str | None = None, has_backup: bool = False):
    """Run a single key through its primary/alternate mode and model discovery."""
    global _working_mode, _working_model, _working_key_fingerprint
    if key_slot == "primary":
        client, primary_mode, _, _ = get_gemini_client()
    else:
        client, primary_mode, _, _ = _build_client_for_key(explicit_key or "", slot="backup")

    if client is None:
        raise RuntimeError("MISSING_KEY")

    active_fingerprint = _active_key_fingerprint.get()
    primary_model = (
        _working_model
        if active_fingerprint and _working_key_fingerprint == active_fingerprint and _working_model
        else configured_model
    )
    modes_to_try = [primary_mode, "vertexai" if primary_mode == "ai_studio" else "ai_studio"]

    last_exc: Exception | None = None
    for mode in modes_to_try:
        if mode == primary_mode:
            c = client
        elif key_slot == "primary":
            c = get_gemini_client(mode=mode)[0]
        else:
            c = _build_client_for_key(explicit_key or "", mode=mode, slot="backup")[0]
        if c is None:
            continue
        candidate_queue: list[str] = [primary_model]
        discovered = False
        idx = 0
        while idx < len(candidate_queue):
            model_name = candidate_queue[idx]
            idx += 1
            temporary_retried = False
            while True:
                try:
                    if stream:
                        resp_stream = c.models.generate_content_stream(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                        first_chunks = []
                        for ch in resp_stream:
                            first_chunks.append(ch)
                            break
                        _working_mode, _working_model = mode, model_name
                        _working_key_fingerprint = active_fingerprint
                        return (first_chunks, resp_stream, c), mode, model_name
                    else:
                        resp = c.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                        _working_mode, _working_model = mode, model_name
                        _working_key_fingerprint = active_fingerprint
                        return resp, mode, model_name
                except Exception as exc:
                    last_exc = exc
                    if _working_model == model_name:
                        _working_model = None
                    if _is_auth_error(exc):
                        break
                    if _is_retryable_model_error(exc) and not discovered:
                        try:
                            discovered_models = _available_generate_models(
                                c, error=exc, exclude=model_name
                            )
                        except Exception as discovery_error:
                            last_exc = discovery_error
                            if _is_auth_error(discovery_error):
                                break
                            raise
                        discovered = True
                        for cand in discovered_models[:6]:
                            if cand not in candidate_queue:
                                candidate_queue.append(cand)
                        break
                    if discovered and idx < len(candidate_queue) and (
                        _is_retryable_model_error(exc)
                        or _is_temporary_error(exc)
                        or _classify_error(exc)[0] == "network"
                    ):
                        logger.warning(
                            "Discovered Gemini model %s failed (%s); trying next available model.",
                            model_name,
                            _format_exception(exc),
                        )
                        break
                    if _is_temporary_error(exc) and not temporary_retried:
                        temporary_retried = True
                        continue
                    if (
                        not discovered
                        and model_name != configured_model
                        and callable(getattr(c.models, "list", None))
                        and (
                            _is_temporary_error(exc)
                            or _classify_error(exc)[0] == "network"
                        )
                    ):
                        try:
                            discovered_models = _available_generate_models(c, exclude=model_name)
                        except Exception as discovery_error:
                            last_exc = discovery_error
                            if _is_auth_error(discovery_error):
                                break
                            raise exc
                        discovered = True
                        for cand in discovered_models[:6]:
                            if cand not in candidate_queue:
                                candidate_queue.append(cand)
                        logger.warning(
                            "Cached Gemini model %s failed (%s); switching to discovered candidate.",
                            model_name,
                            _format_exception(exc),
                        )
                        break
                    raise
            if last_exc is not None and _is_auth_error(last_exc):
                break
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini client mode could be initialized.")


def _run_gemini_with_fallback(
    contents,
    system_instruction: str | None = None,
    stream: bool = False,
    response_mime_type: str | None = None,
    response_schema=None,
):
    """
    Try primary key (GEMINI_API_KEY) with AIza/AQ mode fallback + models.list() discovery;
    if primary fails with auth, permission, quota, or missing-key error, retry once with GEMINI_API_KEY_2.
    """
    from google.genai import types

    primary_key, backup_key = get_configured_keys()
    has_distinct_backup = bool(backup_key and backup_key != primary_key)
    configured_model = get_gemini_model_name()

    cfg_kwargs = {"temperature": 0.5, "max_output_tokens": 1500}
    if system_instruction:
        cfg_kwargs["system_instruction"] = system_instruction
    if response_mime_type:
        cfg_kwargs["response_mime_type"] = response_mime_type
    if response_schema is not None:
        cfg_kwargs["response_schema"] = response_schema
    config = types.GenerateContentConfig(**cfg_kwargs)

    try:
        return _run_for_key(
            contents,
            config,
            configured_model=configured_model,
            stream=stream,
            key_slot="primary",
            has_backup=has_distinct_backup,
        )
    except Exception as primary_exc:
        if has_distinct_backup and _should_try_backup_key(primary_exc):
            err_code, _ = _classify_error(primary_exc)
            logger.warning(
                "Primary Gemini key failed (%s); retrying once with backup key.",
                err_code,
            )
            return _run_for_key(
                contents,
                config,
                configured_model=configured_model,
                stream=stream,
                key_slot="backup",
                explicit_key=backup_key,
                has_backup=False,
            )
        raise


def stream_gemini_reply(user, message: str, preferred_lang: str = "en-US") -> tuple[Iterator[str], str, str | None]:
    """Return (text_chunk_iterator, context_summary, error_code_or_none)."""
    system_instruction, prompt_text, ctx_summary = build_dynamic_prompt(user, message, preferred_lang)
    try:
        (first_chunks, resp_stream, active_client), _, _ = _run_gemini_with_fallback(
            prompt_text, system_instruction=system_instruction, stream=True
        )
    except Exception as exc:
        err_code, _ = _classify_error(exc)
        logger.warning("Gemini request failed (%s); returning static offline answer: %s", err_code, _format_exception(exc))
        offline_reply = generate_static_answer(user, message, preferred_lang=preferred_lang)
        return iter([offline_reply]), ctx_summary, err_code

    def _generator() -> Iterator[str]:
        emitted = False
        try:
            for ch in first_chunks:
                t = _extract_response_text(ch, strip=False)
                if t:
                    emitted = True
                    yield t
            for ch in resp_stream:
                t = _extract_response_text(ch, strip=False)
                if t:
                    emitted = True
                    yield t
            if not emitted:
                if any(_is_blocked_response(ch) for ch in first_chunks):
                    yield "Gemini could not provide a response to that request. Please try rephrasing it."
                else:
                    yield "No reply text was returned by Gemini. Please try rephrasing."
        except Exception as exc:
            err_code, err_msg = _classify_error(exc)
            logger.warning("Gemini streaming failed (%s): %s", err_code, _format_exception(exc))
            if not emitted:
                yield generate_static_answer(user, message, preferred_lang=preferred_lang)
            else:
                if settings.DEBUG:
                    err_msg = f"{err_msg} Technical detail: {_safe_exception_text(exc)}"
                yield f"\n\n{err_msg}"
        finally:
            close_fn = getattr(active_client, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    return _generator(), ctx_summary, None


def generate_gemini_reply(user, message: str, preferred_lang: str = "en-US") -> tuple[str, str, str, str | None]:
    """Non-streaming Gemini reply; returns (text, mode, context_summary, error_code_or_none)."""
    system_instruction, prompt_text, ctx_summary = build_dynamic_prompt(user, message, preferred_lang)
    try:
        resp, mode, _ = _run_gemini_with_fallback(
            prompt_text, system_instruction=system_instruction, stream=False
        )
        text = _extract_response_text(resp)
        if not text:
            if _is_blocked_response(resp):
                return "Gemini could not provide a response to that request. Please try rephrasing it.", "fallback", ctx_summary, "blocked"
            return "Gemini returned an empty response. Please try asking your question another way.", "fallback", ctx_summary, "empty"
        return text, mode, ctx_summary, None
    except Exception as exc:
        err_code, _ = _classify_error(exc)
        logger.warning("Gemini request failed (%s); returning static offline answer: %s", err_code, _format_exception(exc))
        offline_reply = generate_static_answer(user, message, preferred_lang=preferred_lang)
        return offline_reply, "offline", ctx_summary, err_code


def generate_plain_text_with_gemini(prompt: str) -> tuple[str, str, str | None]:
    """Single-turn plain-text Gemini call reusing configured keys, mode fallback, and model discovery."""
    try:
        resp, mode, _ = _run_gemini_with_fallback(
            prompt, system_instruction=None, stream=False
        )
        text = _extract_response_text(resp)
        if not text:
            err_code = "blocked" if _is_blocked_response(resp) else "empty"
            return "", "fallback", err_code
        return text, mode, None
    except Exception as exc:
        err_code, _ = _classify_error(exc)
        logger.warning("Gemini plain-text advisory failed (%s): %s", err_code, _format_exception(exc))
        return "", "fallback", err_code


def generate_structured_json_with_gemini(
    prompt: str,
    response_schema=None,
) -> tuple[str, str, str, str | None]:
    """
    Single-turn structured JSON Gemini call using response_mime_type='application/json'
    and response_schema. Reuses key, mode, model discovery, 20s timeout, and 429/500/503 retry.
    Returns (raw_json_text, client_mode, model_used, error_code_or_none).
    """
    try:
        resp, mode, model_used = _run_gemini_with_fallback(
            prompt,
            system_instruction=None,
            stream=False,
            response_mime_type="application/json",
            response_schema=response_schema,
        )
        text = _extract_response_text(resp)
        if not text:
            err_code = "blocked" if _is_blocked_response(resp) else "empty"
            return "", "fallback", model_used, err_code
        return text, mode, model_used, None
    except Exception as exc:
        err_code, _ = _classify_error(exc)
        logger.warning("Gemini structured advisory failed (%s): %s", err_code, _format_exception(exc))
        return "", "fallback", get_gemini_model_status(), err_code


def transcribe_audio_with_gemini(audio_bytes: bytes, mime_type: str = "audio/webm", preferred_lang: str = "en-US") -> tuple[str, str | None]:
    """Transcribe recorded audio bytes using Gemini multimodal input."""
    try:
        from google.genai import types

        lang_name = LANGUAGE_NAMES.get(preferred_lang, "English")
        prompt = (
            f"Transcribe the farmer's spoken question accurately in {lang_name} "
            "(or the spoken language). Return ONLY the transcribed text with no commentary."
        )
        contents = [
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
            prompt,
        ]
        resp, _, _ = _run_gemini_with_fallback(contents, system_instruction=None, stream=False)
        return _extract_response_text(resp), None
    except Exception as exc:
        err_code, _ = _classify_error(exc)
        logger.warning("Gemini transcription failed (%s): %s", err_code, _format_exception(exc))
        return "", err_code


def check_gemini_health() -> dict:
    """Diagnostic check used by `python manage.py check_gemini`."""
    env_path = get_env_path()
    primary_key, backup_key = get_configured_keys()
    key_loaded = bool(primary_key)
    backup_key_loaded = bool(backup_key)
    info = {
        "env_found": env_path.exists(),
        "env_path": str(env_path),
        "key_loaded": key_loaded,
        "masked_key": _mask_key(primary_key),
        "backup_key_loaded": backup_key_loaded,
        "backup_masked_key": _mask_key(backup_key),
        "key_used": None,
        "configured_model": get_gemini_model_name(),
        "working_mode": None,
        "working_model": get_gemini_model_status(),
        "test_reply": None,
        "error": None,
    }
    try:
        info["google_genai_version"] = version("google-genai")
    except PackageNotFoundError:
        info["google_genai_version"] = "not installed"
    if not key_loaded and not backup_key_loaded:
        info["error"] = "ValueError: GEMINI_API_KEY is empty or missing in .env."
        return info

    try:
        resp, mode, model_used = _run_gemini_with_fallback(
            "Say hello",
            system_instruction=None,
            stream=False,
        )
        info["working_mode"] = mode
        info["working_model"] = model_used
        info["key_used"] = _active_key_slot.get()
        reply_text = _extract_response_text(resp)
        if not reply_text:
            info["error"] = "RuntimeError: Gemini returned an empty or blocked response (response.text was None)."
        else:
            info["test_reply"] = reply_text
    except Exception as exc:
        info["working_model"] = get_gemini_model_status()
        info["error"] = _format_exception(exc)
    return info
