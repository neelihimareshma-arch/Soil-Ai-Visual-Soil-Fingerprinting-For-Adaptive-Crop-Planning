from __future__ import annotations

import json
from datetime import datetime

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.decorators import admin_required, farmer_required
from accounts.models import User
from ml.config import SOIL_PROFILES, clean_class_name
from ml.predict import recommend_crops
from predictions.models import SoilPrediction
from .forms import ThingSpeakChannelForm
from .models import ThingSpeakChannel
from .rules import DEFAULT_FIELD_MAPPING
from .service import (
    THINGSPEAK_BASE,
    fetch_thingspeak_feeds,
    generate_demo_feeds,
    get_env_thingspeak_config,
    get_farmer_sensor_payload,
    test_thingspeak_connection,
)

SOIL_DROPDOWN_CHOICES = ["Alluvial", "Black", "Clay", "Laterite", "Loamy", "Mountain", "Red", "Sandy", "Yellow"]


def _is_demo_enabled(request) -> bool:
    if "demo" in request.GET:
        flag = request.GET.get("demo") in ("1", "true", "yes", "on")
        request.session["thingspeak_demo_mode"] = flag
        return flag
    return bool(request.session.get("thingspeak_demo_mode", False))


@farmer_required
def farmer_live_sensors_view(request):
    demo_mode = _is_demo_enabled(request)
    payload = get_farmer_sensor_payload(request.user, force_demo=demo_mode, results=50)

    latest_pred = SoilPrediction.objects.filter(user=request.user).first()
    default_soil = "Loamy"
    if latest_pred:
        cleaned = clean_class_name(latest_pred.soil_type)
        if cleaned in SOIL_DROPDOWN_CHOICES:
            default_soil = cleaned
        elif latest_pred.crop_soil_type in SOIL_DROPDOWN_CHOICES:
            default_soil = latest_pred.crop_soil_type

    latest_sensor_pred = SoilPrediction.objects.filter(
        user=request.user, mode=SoilPrediction.Mode.THINGSPEAK
    ).first()

    return render(
        request,
        "thingspeak/farmer_live.html",
        {
            "payload": payload,
            "payload_json": json.dumps(payload),
            "demo_mode": demo_mode,
            "soil_choices": SOIL_DROPDOWN_CHOICES,
            "default_soil": default_soil,
            "latest_sensor_pred": latest_sensor_pred,
        },
    )


@farmer_required
def farmer_live_api(request):
    demo_mode = _is_demo_enabled(request)
    payload = get_farmer_sensor_payload(request.user, force_demo=demo_mode, results=50)
    return JsonResponse(payload)


@farmer_required
@require_POST
def predict_from_sensors_view(request):
    demo_mode = _is_demo_enabled(request)
    payload = get_farmer_sensor_payload(request.user, force_demo=demo_mode, results=20)
    latest = payload.get("latest") or {}

    if not payload.get("ok") or not latest:
        err = payload.get("error") or "No live sensor values available to predict."
        messages.error(request, err)
        return redirect("thingspeak:farmer_live")

    soil_type = (request.POST.get("soil_type") or "Loamy").strip()
    prof = SOIL_PROFILES.get(clean_class_name(soil_type)) or SOIL_PROFILES.get("Alluvial")

    def _pick(key: str, fallback: float) -> float:
        val = latest.get(key)
        return float(val) if val is not None else float(fallback)

    n_val = _pick("N", prof["nitrogen"])
    p_val = _pick("P", prof["phosphorus"])
    k_val = _pick("K", prof["potassium"])
    ph_val = _pick("ph", prof["ph"])
    temp_val = _pick("temperature", prof["temperature"])
    rain_val = _pick("rainfall", prof["rainfall"])

    try:
        res = recommend_crops(
            soil_type=soil_type,
            nitrogen=n_val,
            phosphorus=p_val,
            potassium=k_val,
            ph=ph_val,
            rainfall=rain_val,
            temperature=temp_val,
        )
        pred = SoilPrediction.objects.create(
            user=request.user,
            mode=SoilPrediction.Mode.THINGSPEAK,
            collection_method="ThingSpeak Demo" if payload.get("is_demo") else "ThingSpeak Live",
            notes=f"Channel: {payload.get('channel_name')} (#{payload.get('channel_id')})",
            soil_type=res["soil_type"],
            crop_soil_type=res["crop_soil_type"],
            confidence=res["top_3_crops"][0]["score"] if res["top_3_crops"] else 100.0,
            nitrogen=n_val,
            phosphorus=p_val,
            potassium=k_val,
            ph=ph_val,
            rainfall=rain_val,
            temperature=temp_val,
            recommended_crop=res["recommended_crop"],
            top_crops=res["top_3_crops"],
            advisory=res["advisory"],
        )
        messages.success(
            request,
            f"ThingSpeak sensor prediction saved: {pred.recommended_crop} ({pred.confidence:.1f}% match).",
        )
        return redirect("predictions:detail", pk=pred.id)
    except Exception as exc:
        messages.error(request, f"Sensor crop prediction failed: {exc}")
        return redirect("thingspeak:farmer_live")


# ---------------- ADMIN: Sensors (ThingSpeak) ----------------

@admin_required
def admin_sensors_view(request):
    if request.method == "POST":
        form = ThingSpeakChannelForm(request.POST)
        if form.is_valid():
            ch = form.save()
            messages.success(request, f"Added ThingSpeak channel '{ch.name}' (#{ch.channel_id}).")
            return redirect("thingspeak:admin_sensors")
        messages.error(request, "Please check the ThingSpeak channel form fields.")
    else:
        form = ThingSpeakChannelForm()

    channels = list(ThingSpeakChannel.objects.select_related("owner").all())
    env_cfg = get_env_thingspeak_config()
    demo_mode = request.GET.get("demo") == "1"

    channel_cards = []
    online_count = 0
    offline_count = 0
    recent_readings = []

    for ch in channels:
        if ch.is_active:
            feed = (
                generate_demo_feeds(channel_name=f"{ch.name} (Demo)", results=30)
                if demo_mode
                else fetch_thingspeak_feeds(
                    channel_id=ch.channel_id,
                    read_api_key=ch.read_api_key,
                    field_mapping=ch.field_mapping,
                    results=30,
                    offline_minutes=ch.offline_after_minutes,
                    channel_name=ch.name,
                    use_cache=True,
                )
            )
            if feed.get("online"):
                online_count += 1
            else:
                offline_count += 1
            latest = feed.get("latest") or {}
            if latest:
                recent_readings.append({
                    "channel_name": ch.name,
                    "channel_id": ch.channel_id,
                    "online": feed.get("online"),
                    "last_updated": feed.get("last_updated_display"),
                    **latest,
                })
        else:
            feed = {
                "ok": False,
                "online": False,
                "status_label": "Disabled",
                "latest": {},
                "series": [],
                "error": "Channel disabled.",
                "last_updated_display": "-",
            }
            offline_count += 1

        channel_cards.append({
            "channel": ch,
            "feed": feed,
            "series_json": json.dumps(feed.get("series") or []),
            "mapping_summary": ", ".join(
                f"{k}->{v}" for k, v in (ch.field_mapping or DEFAULT_FIELD_MAPPING).items() if v
            ),
        })

    # If no DB channels exist, show .env fallback card or demo status
    env_feed = None
    if not channels and env_cfg["channel_id"]:
        env_feed = (
            generate_demo_feeds(channel_name="Env Default (Demo)", results=30)
            if demo_mode
            else fetch_thingspeak_feeds(
                channel_id=env_cfg["channel_id"],
                read_api_key=env_cfg["read_api_key"],
                field_mapping=DEFAULT_FIELD_MAPPING,
                results=30,
                offline_minutes=env_cfg["offline_minutes"],
                channel_name="Default .env Channel",
                use_cache=True,
            )
        )
        if env_feed.get("online"):
            online_count += 1
        else:
            offline_count += 1
        if env_feed.get("latest"):
            recent_readings.append({
                "channel_name": "Default .env Channel",
                "channel_id": env_cfg["channel_id"],
                "online": env_feed.get("online"),
                "last_updated": env_feed.get("last_updated_display"),
                **env_feed["latest"],
            })

    # Filter sensor-based predictions by farmer & date
    farmer_filter = (request.GET.get("farmer") or "").strip()
    date_filter = (request.GET.get("date") or "").strip()
    sensor_preds = SoilPrediction.objects.filter(mode=SoilPrediction.Mode.THINGSPEAK).select_related("user")
    if farmer_filter and farmer_filter.isdigit():
        sensor_preds = sensor_preds.filter(user_id=int(farmer_filter))
    if date_filter:
        try:
            d = datetime.strptime(date_filter, "%Y-%m-%d").date()
            sensor_preds = sensor_preds.filter(created_at__date=d)
        except ValueError:
            pass

    farmers_list = User.objects.filter(role=User.Role.FARMER).order_by("username")

    return render(
        request,
        "thingspeak/admin_sensors.html",
        {
            "form": form,
            "channel_cards": channel_cards,
            "total_channels": len(channels) + (1 if (not channels and env_cfg["channel_id"]) else 0),
            "online_count": online_count,
            "offline_count": offline_count,
            "sensor_pred_count": SoilPrediction.objects.filter(mode=SoilPrediction.Mode.THINGSPEAK).count(),
            "recent_readings": recent_readings,
            "env_cfg": {"channel_id": env_cfg["channel_id"], "has_read_key": bool(env_cfg["read_api_key"])},
            "env_feed": env_feed,
            "env_series_json": json.dumps(env_feed.get("series") or []) if env_feed else "[]",
            "sensor_preds": sensor_preds[:50],
            "farmers_list": farmers_list,
            "farmer_filter": farmer_filter,
            "date_filter": date_filter,
            "demo_mode": demo_mode,
        },
    )


@admin_required
def admin_channel_edit_view(request, pk: int):
    ch = get_object_or_404(ThingSpeakChannel, pk=pk)
    if request.method == "POST":
        form = ThingSpeakChannelForm(request.POST, instance=ch)
        if form.is_valid():
            form.save()
            messages.success(request, f"Updated ThingSpeak channel '{ch.name}'.")
            return redirect("thingspeak:admin_sensors")
    else:
        form = ThingSpeakChannelForm(instance=ch)
    return render(
        request,
        "thingspeak/admin_channel_edit.html",
        {"form": form, "channel": ch, "has_read_key": bool(ch.read_api_key)},
    )


@admin_required
@require_POST
def admin_channel_delete_view(request, pk: int):
    ch = get_object_or_404(ThingSpeakChannel, pk=pk)
    name = ch.name
    ch.delete()
    messages.success(request, f"Deleted ThingSpeak channel '{name}'.")
    return redirect("thingspeak:admin_sensors")


@admin_required
def admin_channel_test_view(request, pk: int):
    ch = get_object_or_404(ThingSpeakChannel, pk=pk)
    res = test_thingspeak_connection(
        channel_id=ch.channel_id,
        read_api_key=ch.read_api_key,
        field_mapping=ch.field_mapping,
        offline_minutes=ch.offline_after_minutes,
    )
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", ""):
        return JsonResponse(res)

    if res["ok"]:
        messages.success(request, f"[{ch.name}] {res['message']} Moisture={res['latest'].get('soil_moisture')}%, Temp={res['latest'].get('temperature')}°C, pH={res['latest'].get('ph')}")
    else:
        messages.error(request, f"[{ch.name}] {res['message']}")
    return redirect("thingspeak:admin_sensors")
