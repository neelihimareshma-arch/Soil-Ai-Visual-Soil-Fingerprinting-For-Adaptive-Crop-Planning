import json
from collections import Counter
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.decorators import admin_required
from accounts.forms import LoginForm
from accounts.models import User
from predictions.advisory_service import get_stored_ai_advisory
from predictions.models import SoilPrediction
from thingspeak.models import ThingSpeakChannel
from thingspeak.rules import DEFAULT_FIELD_MAPPING
from thingspeak.service import fetch_thingspeak_feeds, get_env_thingspeak_config
from .forms import (
    AdminUserCreateForm,
    AdminUserEditForm,
    ResetUserPasswordForm,
)
from .models import AdminActivityLog, DatasetCollection


def admin_login_view(request):
    if request.user.is_authenticated and request.user.is_admin_role:
        return redirect("adminpanel:dashboard")

    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            if not user.is_admin_role:
                messages.error(request, "This login is restricted to Admin accounts.")
            else:
                login(request, user)
                return redirect("adminpanel:dashboard")
        else:
            messages.error(request, "Invalid admin credentials.")
    else:
        form = LoginForm()
    return render(request, "adminpanel/login.html", {"form": form})


@admin_required
def dashboard_view(request):
    total_users = User.objects.count()
    total_farmers = User.objects.filter(role=User.Role.FARMER).count()

    preds = SoilPrediction.objects.all()
    total_predictions = preds.count()
    today = timezone.localdate()
    predictions_today = preds.filter(created_at__date=today).count()

    dataset_count = DatasetCollection.objects.count()
    dataset_files_count = DatasetCollection.objects.aggregate(total=Sum("total_files")).get("total") or 0

    # Predictions per day (14 days line chart)
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    day_counts = {d.strftime("%b %d"): 0 for d in days}
    start_dt = timezone.now() - timedelta(days=14)
    for dt in preds.filter(created_at__gte=start_dt).values_list("created_at", flat=True):
        key = timezone.localtime(dt).strftime("%b %d")
        if key in day_counts:
            day_counts[key] += 1
    daily_chart = {"labels": list(day_counts.keys()), "values": list(day_counts.values())}

    # Soil type distribution (donut; UI hides chart when empty)
    soil_counts = Counter(s for s in preds.values_list("soil_type", flat=True) if s)
    soil_sorted = soil_counts.most_common(8)
    soil_chart = {"labels": [s[0] for s in soil_sorted], "values": [s[1] for s in soil_sorted]}

    # Top recommended crops (multi-colour bar)
    crop_counts = Counter(c for c in preds.values_list("recommended_crop", flat=True) if c)
    crop_sorted = crop_counts.most_common(6)
    crop_chart = {"labels": [c[0] for c in crop_sorted], "values": [c[1] for c in crop_sorted]}

    # Confidence histogram
    buckets = {"<60%": 0, "60-75%": 0, "75-85%": 0, "85-95%": 0, "95-100%": 0}
    for conf in preds.values_list("confidence", flat=True):
        if conf < 60:
            buckets["<60%"] += 1
        elif conf < 75:
            buckets["60-75%"] += 1
        elif conf < 85:
            buckets["75-85%"] += 1
        elif conf < 95:
            buckets["85-95%"] += 1
        else:
            buckets["95-100%"] += 1
    conf_chart = {"labels": list(buckets.keys()), "values": list(buckets.values())}

    # Prediction mode split (Visual / Manual NPK / Physical / ThingSpeak Sensor)
    mode_labels_map = {
        SoilPrediction.Mode.IMAGE: "Visual Detection",
        SoilPrediction.Mode.MANUAL: "Manual NPK",
        SoilPrediction.Mode.PHYSICAL: "Physical Sample",
        SoilPrediction.Mode.THINGSPEAK: "Sensor (ThingSpeak)",
    }
    mode_counts = Counter(preds.values_list("mode", flat=True))
    mode_labels = []
    mode_values = []
    for code, label in mode_labels_map.items():
        if mode_counts.get(code, 0) > 0:
            mode_labels.append(label)
            mode_values.append(mode_counts[code])
    mode_chart = {"labels": mode_labels, "values": mode_values}

    # Live ThingSpeak sensor channels status & latest readings (cached 15s, no random values)
    sensors_online = 0
    sensors_offline = 0
    sensor_summaries = []
    channels = list(ThingSpeakChannel.objects.filter(is_active=True))
    for ch in channels:
        feed = fetch_thingspeak_feeds(
            channel_id=ch.channel_id,
            read_api_key=ch.read_api_key,
            field_mapping=ch.field_mapping,
            results=5,
            offline_minutes=ch.offline_after_minutes,
            channel_name=ch.name,
            use_cache=True,
        )
        if feed.get("online"):
            sensors_online += 1
        else:
            sensors_offline += 1
        latest = feed.get("latest") or {}
        sensor_summaries.append({
            "name": ch.name,
            "channel_id": ch.channel_id,
            "online": feed.get("online", False),
            "status_label": feed.get("status_label", "Offline"),
            "last_updated": feed.get("last_updated_display", "-"),
            "latest": latest,
            "error": feed.get("error", ""),
        })

    if not channels:
        env_cfg = get_env_thingspeak_config()
        if env_cfg["channel_id"]:
            feed = fetch_thingspeak_feeds(
                channel_id=env_cfg["channel_id"],
                read_api_key=env_cfg["read_api_key"],
                field_mapping=DEFAULT_FIELD_MAPPING,
                results=5,
                offline_minutes=env_cfg["offline_minutes"],
                channel_name="Default .env Channel",
                use_cache=True,
            )
            if feed.get("online"):
                sensors_online += 1
            else:
                sensors_offline += 1
            sensor_summaries.append({
                "name": "Default .env Channel",
                "channel_id": env_cfg["channel_id"],
                "online": feed.get("online", False),
                "status_label": feed.get("status_label", "Offline"),
                "last_updated": feed.get("last_updated_display", "-"),
                "latest": feed.get("latest") or {},
                "error": feed.get("error", ""),
            })

    return render(
        request,
        "adminpanel/dashboard.html",
        {
            "total_users": total_users,
            "total_farmers": total_farmers,
            "total_predictions": total_predictions,
            "predictions_today": predictions_today,
            "dataset_count": dataset_count,
            "dataset_files_count": dataset_files_count,
            "sensors_online": sensors_online,
            "sensors_offline": sensors_offline,
            "sensor_summaries": sensor_summaries,
            "recent_logs": preds.select_related("user")[:8],
            "daily_chart_json": json.dumps(daily_chart),
            "soil_chart_json": json.dumps(soil_chart),
            "has_soil_data": bool(soil_sorted),
            "crop_chart_json": json.dumps(crop_chart),
            "has_crop_data": bool(crop_sorted),
            "conf_chart_json": json.dumps(conf_chart),
            "mode_chart_json": json.dumps(mode_chart),
            "has_mode_data": bool(mode_labels),
        },
    )


@admin_required
def users_list_view(request):
    q = (request.GET.get("q") or "").strip()
    role = request.GET.get("role", "")
    qs = User.objects.all().order_by("-date_joined")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(location__icontains=q))
    if role in (User.Role.ADMIN, User.Role.FARMER):
        qs = qs.filter(role=role)
    return render(request, "adminpanel/users_list.html", {"users": qs, "q": q, "role": role})


@admin_required
def user_create_view(request):
    if request.method == "POST":
        form = AdminUserCreateForm(request.POST)
        if form.is_valid():
            user = form.save()
            messages.success(request, f"Created user '{user.username}'.")
            return redirect("adminpanel:users_list")
    else:
        form = AdminUserCreateForm()
    return render(request, "adminpanel/user_form.html", {"form": form, "title": "Add New User"})


@admin_required
def user_edit_view(request, pk: int):
    target_user = get_object_or_404(User, pk=pk)
    if request.method == "POST":
        form = AdminUserEditForm(request.POST, instance=target_user)
        if form.is_valid():
            form.save()
            messages.success(request, f"Updated user '{target_user.username}'.")
            return redirect("adminpanel:users_list")
    else:
        form = AdminUserEditForm(instance=target_user)
    return render(
        request,
        "adminpanel/user_form.html",
        {"form": form, "title": f"Edit User: {target_user.username}", "target_user": target_user},
    )


@admin_required
def user_reset_password_view(request, pk: int):
    target_user = get_object_or_404(User, pk=pk)
    if request.method == "POST":
        form = ResetUserPasswordForm(request.POST)
        if form.is_valid():
            target_user.set_password(form.cleaned_data["new_password"])
            target_user.save(update_fields=["password"])
            messages.success(request, f"Password updated for '{target_user.username}'.")
            return redirect("adminpanel:users_list")
    else:
        form = ResetUserPasswordForm()
    return render(
        request,
        "adminpanel/user_reset_password.html",
        {"form": form, "target_user": target_user},
    )


@admin_required
def user_toggle_active_view(request, pk: int):
    if request.method == "POST":
        target_user = get_object_or_404(User, pk=pk)
        if target_user == request.user:
            messages.warning(request, "You cannot deactivate your own active admin account.")
        else:
            target_user.is_active = not target_user.is_active
            target_user.save(update_fields=["is_active"])
            state = "activated" if target_user.is_active else "deactivated"
            messages.success(request, f"User '{target_user.username}' {state}.")
    return redirect("adminpanel:users_list")


@admin_required
def user_delete_view(request, pk: int):
    if request.method == "POST":
        target_user = get_object_or_404(User, pk=pk)
        if target_user == request.user:
            messages.warning(request, "You cannot delete your own active admin account.")
        else:
            uname = target_user.username
            target_user.delete()
            messages.success(request, f"Deleted user '{uname}'.")
    return redirect("adminpanel:users_list")


@admin_required
def prediction_logs_view(request):
    q = (request.GET.get("q") or "").strip()
    mode = (request.GET.get("mode") or "").strip()
    qs = SoilPrediction.objects.select_related("user").all()
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q)
            | Q(soil_type__icontains=q)
            | Q(recommended_crop__icontains=q)
            | Q(collection_method__icontains=q)
        )
    if mode in (
        SoilPrediction.Mode.IMAGE,
        SoilPrediction.Mode.MANUAL,
        SoilPrediction.Mode.PHYSICAL,
        SoilPrediction.Mode.THINGSPEAK,
    ):
        qs = qs.filter(mode=mode)
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page", 1))
    for item in page_obj:
        item.stored_ai_advisory = get_stored_ai_advisory(item)
    activity_logs = AdminActivityLog.objects.select_related("user").all()[:20]
    return render(
        request,
        "adminpanel/logs.html",
        {
            "page_obj": page_obj,
            "q": q,
            "mode": mode,
            "activity_logs": activity_logs,
        },
    )
