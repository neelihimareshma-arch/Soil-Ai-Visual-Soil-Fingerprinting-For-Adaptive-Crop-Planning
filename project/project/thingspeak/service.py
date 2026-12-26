"""
ThingSpeak REST API client, caching, range validation, and local Demo Data generator.
read_api_key is kept strictly server-side and never included in returned dicts or logs.
"""

from __future__ import annotations

import hashlib
import math
import os
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from dotenv import load_dotenv

from .models import ThingSpeakChannel
from .rules import DEFAULT_FIELD_MAPPING, VALID_RANGES, evaluate_sensor_alerts

THINGSPEAK_BASE = "https://api.thingspeak.com"
REQUEST_TIMEOUT = 8
CACHE_TTL = getattr(settings, "THINGSPEAK_CACHE_TTL_SECONDS", 15)


def get_env_thingspeak_config() -> dict:
    env_path = Path(settings.BASE_DIR) / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=True)
    return {
        "channel_id": (os.getenv("THINGSPEAK_CHANNEL_ID") or "").strip(),
        "read_api_key": (os.getenv("THINGSPEAK_READ_KEY") or "").strip(),
        "write_api_key": (os.getenv("THINGSPEAK_WRITE_KEY") or "").strip(),
        "offline_minutes": max(1, int(os.getenv("THINGSPEAK_OFFLINE_MINUTES", str(getattr(settings, "THINGSPEAK_OFFLINE_MINUTES", 5))) or 5)),
    }


def resolve_channel_for_farmer(user) -> dict | None:
    """Resolve active channel: farmer-owned -> shared default -> .env fallback."""
    if user and user.is_authenticated:
        owned = ThingSpeakChannel.objects.filter(owner=user, is_active=True).order_by("-updated_at").first()
        if owned:
            return _channel_obj_to_cfg(owned)

    shared = ThingSpeakChannel.objects.filter(is_shared_default=True, is_active=True).order_by("-updated_at").first()
    if shared:
        return _channel_obj_to_cfg(shared)

    env_cfg = get_env_thingspeak_config()
    if env_cfg["channel_id"]:
        return {
            "id": None,
            "name": "Default .env ThingSpeak Channel",
            "channel_id": env_cfg["channel_id"],
            "read_api_key": env_cfg["read_api_key"],
            "field_mapping": dict(DEFAULT_FIELD_MAPPING),
            "offline_after_minutes": env_cfg["offline_minutes"],
            "source": "env",
        }
    return None


def _channel_obj_to_cfg(ch: ThingSpeakChannel) -> dict:
    mapping = dict(DEFAULT_FIELD_MAPPING)
    if isinstance(ch.field_mapping, dict):
        for k, v in ch.field_mapping.items():
            if k in mapping and (v in VALID_RANGES or v == ""):
                mapping[k] = v
    return {
        "id": ch.id,
        "name": ch.name,
        "channel_id": (ch.channel_id or "").strip(),
        "read_api_key": (ch.read_api_key or "").strip(),
        "field_mapping": mapping,
        "offline_after_minutes": max(1, int(ch.offline_after_minutes or 5)),
        "source": "db",
    }


def _parse_ts(ts_str: str | None) -> datetime | None:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        return dt
    except Exception:
        return None


def _parse_entry(entry: dict, field_mapping: dict) -> tuple[dict, list[str]]:
    parsed: dict = {}
    warnings: list[str] = []
    dt = _parse_ts(entry.get("created_at"))
    parsed["created_at"] = dt.isoformat() if dt else ""
    parsed["label"] = timezone.localtime(dt).strftime("%H:%M:%S") if dt else "--:--"
    parsed["entry_id"] = entry.get("entry_id")

    for ts_field, metric in field_mapping.items():
        if not metric or metric not in VALID_RANGES:
            continue
        raw_val = entry.get(ts_field)
        if raw_val in (None, "", "null"):
            parsed[metric] = None
            continue
        try:
            val = float(raw_val)
        except (TypeError, ValueError):
            parsed[metric] = None
            warnings.append(f"Non-numeric value for {metric} in {ts_field}")
            continue
        lo, hi = VALID_RANGES[metric]
        if not (lo <= val <= hi):
            parsed[metric] = None
            warnings.append(f"Out-of-range {metric}={val} (allowed {lo}..{hi})")
        else:
            parsed[metric] = round(val, 2)
    return parsed, warnings


def _interpret_http_error(resp: requests.Response) -> str:
    status = resp.status_code
    body = (resp.text or "").strip()
    if status in (401, 403) or body == "-1":
        return "Authentication failed: wrong Read API Key for this private ThingSpeak channel."
    if status == 404:
        return "Channel not found: check that the ThingSpeak Channel ID exists."
    if status == 429:
        return "ThingSpeak rate limit reached (15-second free-tier limit). Please retry shortly."
    return f"ThingSpeak returned HTTP {status}."


def fetch_thingspeak_feeds(
    channel_id: str,
    read_api_key: str = "",
    field_mapping: dict | None = None,
    results: int = 50,
    offline_minutes: int = 5,
    channel_name: str = "ThingSpeak Channel",
    use_cache: bool = True,
) -> dict:
    """Fetch, parse, validate, and cache (15s) ThingSpeak channel feeds."""
    cid = (channel_id or "").strip()
    if not cid or not cid.isdigit():
        return {
            "ok": False,
            "configured": bool(cid),
            "channel_name": channel_name,
            "channel_id": cid,
            "online": False,
            "status_label": "Invalid Channel",
            "last_updated": None,
            "latest": {},
            "series": [],
            "alerts": [],
            "warnings": [],
            "error": "Invalid ThingSpeak Channel ID (must be numeric).",
            "is_demo": False,
        }

    key_hash = hashlib.sha256((read_api_key or "").encode("utf-8")).hexdigest()[:8]
    cache_key = f"thingspeak_feed:{cid}:{key_hash}:{results}"
    if use_cache:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

    mapping = dict(DEFAULT_FIELD_MAPPING)
    if field_mapping:
        mapping.update({k: v for k, v in field_mapping.items() if k in mapping})

    url = f"{THINGSPEAK_BASE}/channels/{cid}/feeds.json"
    params = {"results": results}
    if read_api_key:
        params["api_key"] = read_api_key

    try:
        resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except requests.Timeout:
        return _err_payload(cid, channel_name, "Request to ThingSpeak timed out.")
    except requests.RequestException as exc:
        return _err_payload(cid, channel_name, f"Network error reaching ThingSpeak: {exc}")

    if resp.status_code != 200:
        return _err_payload(cid, channel_name, _interpret_http_error(resp))

    try:
        data = resp.json()
    except ValueError:
        return _err_payload(cid, channel_name, "Invalid JSON payload received from ThingSpeak.")

    if data == -1 or (isinstance(data, dict) and str(data.get("error", "")).strip()):
        msg = data.get("error") if isinstance(data, dict) else "Wrong Read API Key or unauthorized access."
        return _err_payload(cid, channel_name, f"ThingSpeak error: {msg}")

    ch_info = data.get("channel") or {}
    feeds = data.get("feeds") or []
    resolved_name = channel_name or ch_info.get("name") or f"Channel {cid}"

    if not feeds:
        payload = {
            "ok": True,
            "configured": True,
            "channel_name": resolved_name,
            "channel_id": cid,
            "online": False,
            "status_label": "Empty Feed",
            "last_updated": None,
            "last_updated_display": "No entries yet",
            "latest": {},
            "series": [],
            "alerts": [],
            "warnings": [],
            "error": "Connected to ThingSpeak, but this channel has no sensor readings yet.",
            "is_demo": False,
        }
        if use_cache:
            cache.set(cache_key, payload, CACHE_TTL)
        return payload

    series: list[dict] = []
    all_warnings: list[str] = []
    for entry in feeds:
        parsed, warns = _parse_entry(entry, mapping)
        series.append(parsed)
        all_warnings.extend(warns)

    latest = series[-1]
    latest_dt = _parse_ts(latest.get("created_at"))
    now = timezone.now()
    if latest_dt:
        age_sec = (now - latest_dt).total_seconds()
        is_online = age_sec <= (max(1, offline_minutes) * 60)
        last_updated_display = timezone.localtime(latest_dt).strftime("%b %d, %Y %H:%M:%S")
    else:
        is_online = False
        last_updated_display = "Unknown timestamp"

    payload = {
        "ok": True,
        "configured": True,
        "channel_name": resolved_name,
        "channel_id": cid,
        "online": is_online,
        "status_label": "Online" if is_online else f"Offline (> {offline_minutes}m old)",
        "last_updated": latest.get("created_at"),
        "last_updated_display": last_updated_display,
        "latest": latest,
        "series": series,
        "alerts": evaluate_sensor_alerts(latest),
        "warnings": list(dict.fromkeys(all_warnings))[:5],
        "error": "" if is_online else f"Sensor feed is offline (last update: {last_updated_display}). Showing last recorded values.",
        "is_demo": False,
    }
    if use_cache:
        cache.set(cache_key, payload, CACHE_TTL)
    return payload


def _err_payload(cid: str, name: str, err_msg: str) -> dict:
    return {
        "ok": False,
        "configured": True,
        "channel_name": name,
        "channel_id": cid,
        "online": False,
        "status_label": "Connection Error",
        "last_updated": None,
        "last_updated_display": "-",
        "latest": {},
        "series": [],
        "alerts": [],
        "warnings": [],
        "error": err_msg,
        "is_demo": False,
    }


def test_thingspeak_connection(
    channel_id: str,
    read_api_key: str = "",
    field_mapping: dict | None = None,
    offline_minutes: int = 5,
) -> dict:
    """Uncached quick test against /feeds/last.json (falls back to feeds.json?results=1)."""
    cid = (channel_id or "").strip()
    if not cid or not cid.isdigit():
        return {"ok": False, "message": "Invalid Channel ID (must be digits).", "latest": {}, "online": False}

    mapping = dict(DEFAULT_FIELD_MAPPING)
    if field_mapping:
        mapping.update({k: v for k, v in field_mapping.items() if k in mapping})

    url = f"{THINGSPEAK_BASE}/channels/{cid}/feeds/last.json"
    params = {"api_key": read_api_key} if read_api_key else {}
    try:
        resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        return {"ok": False, "message": f"Network error: {exc}", "latest": {}, "online": False}

    if resp.status_code != 200:
        return {"ok": False, "message": _interpret_http_error(resp), "latest": {}, "online": False}

    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "message": "Invalid JSON returned by ThingSpeak.", "latest": {}, "online": False}

    if not data or data == -1:
        return {
            "ok": False,
            "message": "Authentication failed or channel feed is empty (check Read API Key).",
            "latest": {},
            "online": False,
        }

    parsed, warns = _parse_entry(data, mapping)
    dt = _parse_ts(parsed.get("created_at"))
    online = bool(dt and (timezone.now() - dt).total_seconds() <= max(1, offline_minutes) * 60)
    disp = timezone.localtime(dt).strftime("%b %d, %Y %H:%M:%S") if dt else "Unknown"
    return {
        "ok": True,
        "message": f"Connected! Last reading at {disp} ({'Online' if online else 'Offline'}).",
        "latest": parsed,
        "online": online,
        "warnings": warns,
        "last_updated": disp,
    }


def generate_demo_feeds(channel_name: str = "Demo Virtual Weather & Soil Station", results: int = 50) -> dict:
    """Generate realistic local demo readings when Demo Data mode is enabled."""
    now = timezone.now()
    series: list[dict] = []
    count = max(5, min(50, int(results)))
    for i in range(count):
        ts = now - timedelta(seconds=(count - 1 - i) * 20)
        phase = i * 0.25
        series.append({
            "created_at": ts.isoformat(),
            "label": timezone.localtime(ts).strftime("%H:%M:%S"),
            "entry_id": i + 1,
            "soil_moisture": round(46.0 + 4.5 * math.sin(phase), 1),
            "temperature": round(27.5 + 1.8 * math.cos(phase * 0.7), 1),
            "humidity": round(64.0 + 5.0 * math.sin(phase * 0.5), 1),
            "ph": round(6.6 + 0.15 * math.sin(phase * 0.4), 2),
            "N": round(78.0 + 3.0 * math.cos(phase), 1),
            "P": round(42.0 + 2.0 * math.sin(phase), 1),
            "K": round(48.0 + 2.5 * math.cos(phase * 0.6), 1),
            "rainfall": round(92.0 + 6.0 * math.sin(phase * 0.3), 1),
        })

    latest = series[-1]
    return {
        "ok": True,
        "configured": True,
        "channel_name": channel_name,
        "channel_id": "DEMO",
        "online": True,
        "status_label": "Demo Data Active",
        "last_updated": latest["created_at"],
        "last_updated_display": timezone.localtime(now).strftime("%b %d, %Y %H:%M:%S"),
        "latest": latest,
        "series": series,
        "alerts": evaluate_sensor_alerts(latest),
        "warnings": [],
        "error": "",
        "is_demo": True,
    }


def get_farmer_sensor_payload(user, force_demo: bool = False, results: int = 50) -> dict:
    """Load live ThingSpeak data for the farmer, or demo data when Demo Mode is active."""
    if force_demo:
        return generate_demo_feeds(results=results)

    cfg = resolve_channel_for_farmer(user)
    if not cfg:
        return {
            "ok": False,
            "configured": False,
            "channel_name": "Not Configured",
            "channel_id": "",
            "online": False,
            "status_label": "No Channel Configured",
            "last_updated": None,
            "last_updated_display": "-",
            "latest": {},
            "series": [],
            "alerts": [],
            "warnings": [],
            "error": "No ThingSpeak channel is configured yet. Enable the Demo Data toggle or configure a channel in Admin -> Sensors.",
            "is_demo": False,
        }

    return fetch_thingspeak_feeds(
        channel_id=cfg["channel_id"],
        read_api_key=cfg["read_api_key"],
        field_mapping=cfg["field_mapping"],
        results=results,
        offline_minutes=cfg["offline_after_minutes"],
        channel_name=cfg["name"],
        use_cache=True,
    )
