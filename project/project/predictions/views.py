import io
import json
from collections import Counter

from PIL import Image
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.decorators import farmer_required
from assistant.llm_service import LANGUAGE_NAMES
from .advisory_service import (
    AI_ADVICE_DISCLAIMER,
    get_or_generate_dynamic_advisory,
    get_stored_ai_advisory,
)
from .camera import (
    EXAMPLE_CAMERA_URL,
    CameraConnectionError,
    CameraValidationError,
    camera_manager,
    validate_camera_url,
)
from .forms import ManualPredictionForm
from .ml_service import model_registry, validate_uploaded_image
from .models import SoilPrediction
from .pdf_report import generate_prediction_pdf

ALLOWED_COLLECTION_METHODS = {"Laptop Webcam", "Mobile IP Webcam", "Image Upload"}


def home_view(request):
    if request.user.is_authenticated:
        if request.user.is_admin_role:
            return redirect("adminpanel:dashboard")
        return redirect("predictions:dashboard")
    return render(request, "predictions/home.html")


@farmer_required
def dashboard_view(request):
    qs = SoilPrediction.objects.filter(user=request.user)
    total_count = qs.count()
    image_count = qs.filter(mode=SoilPrediction.Mode.IMAGE).count()
    manual_count = qs.filter(mode=SoilPrediction.Mode.MANUAL).count()
    latest = qs.first()

    crop_counts = Counter(qs.values_list("recommended_crop", flat=True))
    top_crops_sorted = crop_counts.most_common(6)
    crop_chart = {
        "labels": [c[0] for c in top_crops_sorted],
        "values": [c[1] for c in top_crops_sorted],
    }

    return render(
        request,
        "predictions/dashboard.html",
        {
            "total_count": total_count,
            "image_count": image_count,
            "manual_count": manual_count,
            "latest": latest,
            "recent_predictions": qs[:6],
            "crop_chart_json": json.dumps(crop_chart),
            "model_ready": model_registry.ensure_loaded(silent=True),
            "example_camera_url": EXAMPLE_CAMERA_URL,
        },
    )


@farmer_required
def predict_view(request):
    result_prediction = None
    autofill = request.GET.get("autofill")
    if autofill in ("1", "0"):
        request.session["autofill_from_sensors"] = autofill == "1"
    autofill_enabled = bool(request.session.get("autofill_from_sensors", False))
    sensor_note = ""

    if request.method == "POST":
        form = ManualPredictionForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                res = model_registry.predict_crops_from_params(
                    soil_type=cd["soil_type"],
                    nitrogen=cd["nitrogen"],
                    phosphorus=cd["phosphorus"],
                    potassium=cd["potassium"],
                    ph=cd["ph"],
                    rainfall=cd["rainfall"],
                    temperature=cd["temperature"],
                )
                result_prediction = SoilPrediction.objects.create(
                    user=request.user,
                    mode=SoilPrediction.Mode.MANUAL,
                    soil_type=res["soil_type"],
                    crop_soil_type=res["crop_soil_type"],
                    confidence=res["top_3_crops"][0]["score"] if res["top_3_crops"] else 100.0,
                    nitrogen=cd["nitrogen"],
                    phosphorus=cd["phosphorus"],
                    potassium=cd["potassium"],
                    ph=cd["ph"],
                    rainfall=cd["rainfall"],
                    temperature=cd["temperature"],
                    recommended_crop=res["recommended_crop"],
                    top_crops=res["top_3_crops"],
                    advisory=res["advisory"],
                )
                messages.success(request, f"Recommended crop: {result_prediction.recommended_crop}")
            except Exception as exc:
                messages.error(request, f"Prediction failed: {exc}")
    else:
        initial = {}
        if autofill_enabled:
            try:
                from thingspeak.service import get_farmer_sensor_payload

                demo_mode = bool(request.session.get("thingspeak_demo_mode", False))
                sp = get_farmer_sensor_payload(request.user, force_demo=demo_mode, results=5)
                latest = sp.get("latest") or {}
                if sp.get("ok") and latest:
                    if latest.get("N") is not None:
                        initial["nitrogen"] = latest["N"]
                    if latest.get("P") is not None:
                        initial["phosphorus"] = latest["P"]
                    if latest.get("K") is not None:
                        initial["potassium"] = latest["K"]
                    if latest.get("ph") is not None:
                        initial["ph"] = latest["ph"]
                    if latest.get("rainfall") is not None:
                        initial["rainfall"] = latest["rainfall"]
                    if latest.get("temperature") is not None:
                        initial["temperature"] = latest["temperature"]
                    sensor_note = f"Auto-filled from {sp.get('channel_name')} ({sp.get('status_label')})."
                else:
                    sensor_note = sp.get("error") or "No ThingSpeak sensor reading available to auto-fill."
            except Exception:
                sensor_note = "Could not fetch sensor data."
        form = ManualPredictionForm(initial=initial)

    stored_ai = get_stored_ai_advisory(result_prediction) if result_prediction else None
    stored_by_lang = ((result_prediction.advisory or {}).get("ai_by_language") or {}) if result_prediction else {}

    return render(
        request,
        "predictions/predict.html",
        {
            "form": form,
            "prediction": result_prediction,
            "stored_ai_advisory": stored_ai,
            "stored_ai_by_language_json": json.dumps(stored_by_lang),
            "ai_languages": list(LANGUAGE_NAMES.items()),
            "ai_disclaimer": AI_ADVICE_DISCLAIMER,
            "autofill_enabled": autofill_enabled,
            "sensor_note": sensor_note,
        },
    )


@farmer_required
def detect_view(request):
    if request.method == "POST":
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", "")
        image_file = request.FILES.get("image")
        try:
            validate_uploaded_image(image_file)
        except ValidationError as exc:
            if is_ajax:
                return JsonResponse({"error": exc.message}, status=400)
            messages.error(request, exc.message)
            return render(request, "predictions/detect.html")

        overrides = {}
        for field in ("nitrogen", "phosphorus", "potassium", "ph", "rainfall", "temperature"):
            val = request.POST.get(field)
            if val not in (None, ""):
                try:
                    overrides[field] = float(val)
                except ValueError:
                    pass

        raw_method = (request.POST.get("collection_method") or "").strip()
        collection_method = raw_method if raw_method in ALLOWED_COLLECTION_METHODS else ""

        pred = SoilPrediction(
            user=request.user,
            mode=SoilPrediction.Mode.IMAGE,
            collection_method=collection_method,
            image=image_file,
            soil_type="Pending",
            recommended_crop="Pending",
        )
        try:
            pred.save()
        except OSError as exc:
            if is_ajax:
                return JsonResponse(
                    {"error": f"Failed to store the captured soil image in media storage: {exc}"},
                    status=500,
                )
            messages.error(request, f"Image storage failed: {exc}")
            return render(
                request,
                "predictions/detect.html",
                {
                    "model_ready": model_registry.ensure_loaded(silent=True),
                    "example_camera_url": EXAMPLE_CAMERA_URL,
                },
            )

        try:
            res = model_registry.predict_soil_image(pred.image.path, overrides=overrides)
            pred.soil_type = res["soil_type"]
            pred.crop_soil_type = res["crop_soil_type"]
            pred.confidence = res["confidence"]
            pred.nitrogen = res["params"]["nitrogen"]
            pred.phosphorus = res["params"]["phosphorus"]
            pred.potassium = res["params"]["potassium"]
            pred.ph = res["params"]["ph"]
            pred.rainfall = res["params"]["rainfall"]
            pred.temperature = res["params"]["temperature"]
            pred.recommended_crop = res["recommended_crop"]
            pred.top_crops = res["top_3_crops"]
            pred.fingerprint = res["fingerprint"]
            pred.advisory = res["advisory"]
            pred.save()
        except (RuntimeError, FileNotFoundError) as exc:
            pred.delete()
            err_msg = f"Soil classification CNN model is unavailable: {exc}"
            if is_ajax:
                return JsonResponse({"error": err_msg}, status=503)
            messages.error(request, err_msg)
            return render(
                request,
                "predictions/detect.html",
                {
                    "model_ready": model_registry.ensure_loaded(silent=True),
                    "example_camera_url": EXAMPLE_CAMERA_URL,
                },
            )
        except Exception as exc:
            pred.delete()
            if is_ajax:
                return JsonResponse({"error": f"Prediction processing failed: {exc}"}, status=500)
            messages.error(request, f"Detection failed: {exc}")
            return render(
                request,
                "predictions/detect.html",
                {
                    "model_ready": model_registry.ensure_loaded(silent=True),
                    "example_camera_url": EXAMPLE_CAMERA_URL,
                },
            )

        if is_ajax:
            return JsonResponse({
                "id": pred.id,
                "image_url": pred.image.url,
                "mode_display": pred.get_mode_display(),
                "collection_method": pred.collection_method,
                "created_at_display": timezone.localtime(pred.created_at).strftime("%b %d, %Y %H:%M"),
                "soil_type": pred.soil_type,
                "crop_soil_type": pred.crop_soil_type,
                "confidence": pred.confidence,
                "parameters": {
                    "nitrogen": pred.nitrogen,
                    "phosphorus": pred.phosphorus,
                    "potassium": pred.potassium,
                    "ph": pred.ph,
                    "rainfall": pred.rainfall,
                    "temperature": pred.temperature,
                },
                "fingerprint": pred.fingerprint,
                "recommended_crop": pred.recommended_crop,
                "top_3_crops": pred.top_crops,
                "advisory": pred.advisory,
                "ai_advisory_url": reverse("predictions:ai_advisory", args=[pred.id]),
                "ai_disclaimer": AI_ADVICE_DISCLAIMER,
                "pdf_url": reverse("predictions:pdf_report", args=[pred.id]),
                "detail_url": reverse("predictions:detail", args=[pred.id]),
            })

        return redirect("predictions:detail", pk=pred.id)

    return render(
        request,
        "predictions/detect.html",
        {
            "model_ready": model_registry.ensure_loaded(silent=True),
            "example_camera_url": EXAMPLE_CAMERA_URL,
            "ai_languages": list(LANGUAGE_NAMES.items()),
            "ai_disclaimer": AI_ADVICE_DISCLAIMER,
        },
    )


@farmer_required
def history_view(request):
    qs = SoilPrediction.objects.filter(user=request.user)
    mode = request.GET.get("mode", "")
    query = (request.GET.get("q") or "").strip()
    if mode in (
        SoilPrediction.Mode.IMAGE,
        SoilPrediction.Mode.MANUAL,
        SoilPrediction.Mode.PHYSICAL,
        SoilPrediction.Mode.THINGSPEAK,
    ):
        qs = qs.filter(mode=mode)
    if query:
        qs = qs.filter(soil_type__icontains=query) | qs.filter(recommended_crop__icontains=query)
        qs = qs.filter(user=request.user)

    items = list(qs)
    for item in items:
        item.stored_ai_advisory = get_stored_ai_advisory(item)

    return render(
        request,
        "predictions/history.html",
        {"predictions": items, "mode": mode, "query": query},
    )


@farmer_required
def detail_view(request, pk: int):
    pred = get_object_or_404(SoilPrediction, pk=pk, user=request.user)
    stored_ai = get_stored_ai_advisory(pred)
    stored_by_lang = (pred.advisory or {}).get("ai_by_language") or {}
    return render(
        request,
        "predictions/detail.html",
        {
            "prediction": pred,
            "stored_ai_advisory": stored_ai,
            "stored_ai_by_language_json": json.dumps(stored_by_lang),
            "ai_languages": list(LANGUAGE_NAMES.items()),
            "ai_disclaimer": AI_ADVICE_DISCLAIMER,
            "fingerprint_json": json.dumps(pred.fingerprint or {}),
        },
    )


@login_required
@require_POST
def ai_advisory_view(request, pk: int):
    pred = get_object_or_404(SoilPrediction, pk=pk)
    if not (request.user.is_admin_role or pred.user_id == request.user.id):
        return JsonResponse({"error": "Permission denied."}, status=403)

    lang = (request.POST.get("language") or "").strip()
    if not lang and request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
            lang = (body.get("language") or "").strip()
        except (UnicodeDecodeError, json.JSONDecodeError):
            lang = ""

    res = get_or_generate_dynamic_advisory(pred, user=request.user, language=lang or "en-US")
    status_code = 429 if res.get("error_code") == "rate_limited" else 200
    return JsonResponse(res, status=status_code)


def pdf_report_view(request, pk: int):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    if request.user.is_admin_role:
        pred = get_object_or_404(SoilPrediction, pk=pk)
    else:
        pred = get_object_or_404(SoilPrediction, pk=pk, user=request.user)
    try:
        pdf_buf = generate_prediction_pdf(pred)
    except Exception as exc:
        raise Http404(f"Could not generate PDF: {exc}")
    return FileResponse(pdf_buf, as_attachment=True, filename=f"soilprint_report_{pred.id}.pdf")


def _camera_session_key(request) -> str:
    return f"user:{request.user.pk}"


def _extract_camera_url_param(request) -> str:
    if request.content_type and "application/json" in request.content_type:
        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {}
        return str(body.get("camera_url") or "")
    return str(request.POST.get("camera_url") or "")


@farmer_required
@require_POST
def ip_camera_validate_view(request):
    raw_url = _extract_camera_url_param(request)
    try:
        parsed = validate_camera_url(raw_url)
    except CameraValidationError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=400,
        )
    return JsonResponse({
        "ok": True,
        "safe_url": parsed.safe_url,
        "host": parsed.host,
        "port": parsed.port,
        "path": parsed.path,
        "ip_version": parsed.ip_version,
        "is_local_network": parsed.is_local_network,
        "network_warning": parsed.network_warning,
    })


@farmer_required
@require_POST
def ip_camera_connect_view(request):
    raw_url = _extract_camera_url_param(request)
    try:
        snap = camera_manager.start_session(_camera_session_key(request), raw_url)
        return JsonResponse({"ok": True, **snap})
    except CameraValidationError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=400,
        )
    except CameraConnectionError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=exc.status_code,
        )


@farmer_required
@require_GET
def ip_camera_frame_view(request):
    try:
        jpeg_bytes, _meta = camera_manager.get_frame(_camera_session_key(request))
    except CameraConnectionError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=exc.status_code,
        )
    resp = HttpResponse(jpeg_bytes, content_type="image/jpeg")
    resp["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@farmer_required
@require_GET
def ip_camera_status_view(request):
    return JsonResponse({"ok": True, **camera_manager.get_status(_camera_session_key(request))})


@farmer_required
@require_POST
def ip_camera_stop_view(request):
    stopped = camera_manager.stop_session(_camera_session_key(request))
    return JsonResponse({"ok": True, "stopped": stopped, "status": "stopped"})


@farmer_required
@require_POST
def ip_camera_capture_view(request):
    raw_url = _extract_camera_url_param(request)
    try:
        jpeg_bytes, (width, height), _parsed = camera_manager.capture_frame_jpeg(
            _camera_session_key(request),
            raw_url=raw_url or None,
        )
        if not jpeg_bytes:
            raise CameraConnectionError("Captured camera frame is empty.", code="empty_frame", status_code=502)
        img = Image.open(io.BytesIO(jpeg_bytes))
        img.verify()
    except CameraValidationError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=400,
        )
    except CameraConnectionError as exc:
        return JsonResponse(
            {"ok": False, "error": exc.message, "hint": exc.hint, "code": exc.code},
            status=exc.status_code,
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": f"Captured image could not be verified: {exc}", "code": "invalid_capture"},
            status=500,
        )

    resp = HttpResponse(jpeg_bytes, content_type="image/jpeg")
    resp["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp["X-Image-Width"] = str(width)
    resp["X-Image-Height"] = str(height)
    return resp
