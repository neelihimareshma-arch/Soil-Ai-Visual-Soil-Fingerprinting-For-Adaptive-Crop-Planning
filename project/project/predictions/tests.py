import io
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from assistant import llm_service
from predictions.advisory_service import (
    AI_ADVICE_DISCLAIMER,
    AI_ADVICE_LABEL,
    AI_ADVICE_UNAVAILABLE_NOTE,
    RATE_LIMIT_MAX_REQUESTS,
)
from predictions.camera import CameraValidationError, camera_manager, validate_camera_url
from predictions.ml_service import model_registry, validate_uploaded_image
from predictions.models import SoilPrediction


def _make_sample_soil_jpeg(size: tuple[int, int] = (240, 240), color: tuple[int, int, int] = (115, 72, 48)) -> bytes:
    img = Image.new("RGB", size, color=color)
    # Add natural soil-like grain variation so texture/color features are non-trivial
    for x in range(0, size[0], 4):
        for y in range(0, size[1], 4):
            img.putpixel((x, y), (min(255, color[0] + 18), max(0, color[1] - 12), color[2]))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


class _MockIPWebcamHandler(BaseHTTPRequestHandler):
    jpeg_bytes = _make_sample_soil_jpeg()
    disconnect_after_frames = None

    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/video":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            limit = self.disconnect_after_frames or 60
            try:
                for _ in range(limit):
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(self.jpeg_bytes)}\r\n\r\n".encode("ascii")
                        + self.jpeg_bytes
                        + b"\r\n"
                    )
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass
        elif self.path == "/shot.jpg":
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(self.jpeg_bytes)))
            self.end_headers()
            self.wfile.write(self.jpeg_bytes)
        elif self.path == "/auth":
            self.send_response(401)
            self.end_headers()
        elif self.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<html><body><h1>IP Webcam</h1></body></html>")
        else:
            self.send_response(404)
            self.end_headers()


class PredictionTests(TestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(
            username="farmer_pred", password="password123", role=User.Role.FARMER
        )
        self.client.login(username="farmer_pred", password="password123")

    def tearDown(self):
        camera_manager.stop_all()

    def test_manual_prediction_flow(self):
        if not model_registry.ensure_loaded(silent=True):
            self.skipTest("Trained ML models not present yet.")
        resp = self.client.post(
            reverse("predictions:predict"),
            {
                "soil_type": "Alluvial",
                "nitrogen": 110,
                "phosphorus": 45,
                "potassium": 50,
                "ph": 6.3,
                "rainfall": 220,
                "temperature": 28,
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SoilPrediction.objects.filter(user=self.farmer).count(), 1)
        pred = SoilPrediction.objects.first()
        self.assertTrue(len(pred.top_crops) >= 1)

    def test_image_validation_rejects_bad_extension_empty_and_tiny(self):
        bad_file = SimpleUploadedFile("script.txt", b"not an image", content_type="text/plain")
        with self.assertRaises(ValidationError):
            validate_uploaded_image(bad_file)

        empty_file = SimpleUploadedFile("empty.jpg", b"", content_type="image/jpeg")
        with self.assertRaises(ValidationError):
            validate_uploaded_image(empty_file)

        buf = io.BytesIO()
        Image.new("RGB", (4, 4), color=(100, 80, 60)).save(buf, format="JPEG")
        tiny_file = SimpleUploadedFile("tiny.jpg", buf.getvalue(), content_type="image/jpeg")
        with self.assertRaises(ValidationError):
            validate_uploaded_image(tiny_file)

    def test_image_validation_accepts_valid_png(self):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=(110, 80, 50)).save(buf, format="PNG")
        buf.seek(0)
        good_file = SimpleUploadedFile("soil.png", buf.read(), content_type="image/png")
        validate_uploaded_image(good_file)

    def test_camera_url_validation_fixes_combined_ipv4_ipv6_and_invalid_inputs(self):
        # Exact problematic input reported by user must be rejected clearly
        with self.assertRaises(CameraValidationError) as ctx:
            validate_camera_url("100.96.7.128 2401:4900:936f:c0ab:ca34:7836:6154:94de")
        self.assertEqual(ctx.exception.code, "multiple_addresses")
        self.assertIn("IPv4 and IPv6", ctx.exception.message)

        # Space-separated two IPv4s rejected
        with self.assertRaises(CameraValidationError) as ctx2:
            validate_camera_url("192.168.1.105:8080 192.168.1.106:8080")
        self.assertEqual(ctx2.exception.code, "multiple_addresses")

        # Empty input
        with self.assertRaises(CameraValidationError) as ctx_empty:
            validate_camera_url("   ")
        self.assertEqual(ctx_empty.exception.code, "empty_input")

        # Missing port (bare IPv4, URL without port, bare IPv6)
        for bad in ("192.168.1.105", "http://192.168.1.105/video", "2401:4900:936f:c0ab:ca34:7836:6154:94de"):
            with self.assertRaises(CameraValidationError) as cm:
                validate_camera_url(bad)
            self.assertEqual(cm.exception.code, "missing_port")

        # Invalid IP & invalid port & unsupported protocol
        for bad in ("192.168.1.999:8080", "192.168.1:8080", "notanip:8080", "192.168.1.105:99999", "rtsp://192.168.1.105:8080/video"):
            with self.assertRaises(CameraValidationError):
                validate_camera_url(bad)

        # Valid IPv4 + port auto-appends /video without modifying IP
        p1 = validate_camera_url("192.168.1.105:8080")
        self.assertEqual(p1.safe_url, "http://192.168.1.105:8080/video")
        self.assertEqual(p1.host, "192.168.1.105")
        self.assertEqual(p1.port, 8080)
        self.assertTrue(p1.is_local_network)

        # Complete HTTP camera URL preserved
        p2 = validate_camera_url("http://192.168.1.105:8080/video")
        self.assertEqual(p2.safe_url, "http://192.168.1.105:8080/video")

        # Valid bracketed IPv6 + port handled separately
        p3 = validate_camera_url("http://[fe80::1]:8080/video")
        self.assertEqual(p3.ip_version, 6)
        self.assertEqual(p3.safe_url, "http://[fe80::1]:8080/video")
        self.assertTrue(p3.is_local_network)

        # CGNAT single IPv4+port is not silently replaced, and triggers network warning
        p4 = validate_camera_url("100.96.7.128:8080")
        self.assertEqual(p4.host, "100.96.7.128")
        self.assertFalse(p4.is_local_network)
        self.assertIn("carrier-grade NAT", p4.network_warning)

        # Credentials are stripped from safe_url
        p5 = validate_camera_url("http://camuser:secretpass@192.168.1.105:8080/video")
        self.assertEqual(p5.safe_url, "http://192.168.1.105:8080/video")
        self.assertNotIn("secretpass", p5.safe_url)

    def test_dashboard_and_detect_pages_render_live_camera_ui(self):
        dash = self.client.get(reverse("predictions:dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Live Soil Camera")
        self.assertContains(dash, "Laptop Webcam")
        self.assertContains(dash, "Mobile IP Webcam")
        self.assertContains(dash, "Start Camera")
        self.assertContains(dash, "Stop Camera")
        self.assertContains(dash, "Capture Soil Image")
        self.assertContains(dash, "Retake Image")
        self.assertContains(dash, "Predict Soil Type")
        self.assertContains(dash, "http://192.168.1.105:8080/video")

        det = self.client.get(reverse("predictions:detect"))
        self.assertEqual(det.status_code, 200)
        self.assertContains(det, "Laptop Webcam")
        self.assertContains(det, "Mobile IP Webcam")
        self.assertContains(det, "http://192.168.1.105:8080/video")

    def test_ip_camera_connect_stream_capture_stop_and_error_endpoints(self):
        _MockIPWebcamHandler.disconnect_after_frames = None
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockIPWebcamHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # 1. Validation endpoint rejects combined IPv4 + IPv6
            bad_val = self.client.post(
                reverse("predictions:ip_camera_validate"),
                {"camera_url": "100.96.7.128 2401:4900:936f:c0ab:ca34:7836:6154:94de"},
            )
            self.assertEqual(bad_val.status_code, 400)
            self.assertFalse(bad_val.json()["ok"])

            # 2. Wrong stream endpoint (HTML page at /index.html, 404 at /wrong) and auth (401)
            html_err = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"http://127.0.0.1:{port}/index.html"},
            )
            self.assertEqual(html_err.status_code, 400)
            self.assertEqual(html_err.json()["code"], "wrong_endpoint")

            wrong_err = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"http://127.0.0.1:{port}/wrong"},
            )
            self.assertEqual(wrong_err.status_code, 400)
            self.assertEqual(wrong_err.json()["code"], "wrong_endpoint")

            auth_err = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"http://127.0.0.1:{port}/auth"},
            )
            self.assertEqual(auth_err.status_code, 403)
            self.assertEqual(auth_err.json()["code"], "auth_required")

            # 3. Connect cleanly to /video via OpenCV VideoCapture
            conn = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"127.0.0.1:{port}"},
            )
            self.assertEqual(conn.status_code, 200, conn.content.decode())
            cdata = conn.json()
            self.assertTrue(cdata["ok"])
            self.assertEqual(cdata["safe_url"], f"http://127.0.0.1:{port}/video")
            self.assertEqual(cdata["width"], 240)
            self.assertEqual(cdata["height"], 240)

            # 4. Status + live frame proxy
            st = self.client.get(reverse("predictions:ip_camera_status"))
            self.assertEqual(st.status_code, 200)
            self.assertTrue(st.json()["connected"])

            frame_resp = self.client.get(reverse("predictions:ip_camera_frame"))
            self.assertEqual(frame_resp.status_code, 200)
            self.assertEqual(frame_resp["Content-Type"], "image/jpeg")
            self.assertGreater(len(frame_resp.content), 100)

            # 5. Capture soil image via active OpenCV session
            cap_resp = self.client.post(reverse("predictions:ip_camera_capture"), {"camera_url": f"127.0.0.1:{port}"})
            self.assertEqual(cap_resp.status_code, 200)
            self.assertEqual(cap_resp["Content-Type"], "image/jpeg")
            captured_bytes = cap_resp.content
            self.assertGreater(len(captured_bytes), 100)

            # 6. Stop camera cleanly releases OpenCV VideoCapture
            stop_resp = self.client.post(reverse("predictions:ip_camera_stop"))
            self.assertEqual(stop_resp.status_code, 200)
            self.assertTrue(stop_resp.json()["stopped"])

            # 7. Also verify /shot.jpg endpoint works end-to-end
            conn_shot = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"http://127.0.0.1:{port}/shot.jpg"},
            )
            self.assertEqual(conn_shot.status_code, 200)
            shot_frame = self.client.get(reverse("predictions:ip_camera_frame"))
            self.assertEqual(shot_frame.status_code, 200)
            self.client.post(reverse("predictions:ip_camera_stop"))

            # 7b. Verify unexpected camera disconnection is handled safely (no crash, releases VideoCapture)
            _MockIPWebcamHandler.disconnect_after_frames = 2
            conn_disc = self.client.post(
                reverse("predictions:ip_camera_connect"),
                {"camera_url": f"http://127.0.0.1:{port}/video"},
            )
            if conn_disc.status_code == 200:
                deadline = time.monotonic() + 5.0
                last_status = 200
                while time.monotonic() < deadline:
                    fr = self.client.get(reverse("predictions:ip_camera_frame"))
                    last_status = fr.status_code
                    if last_status != 200:
                        break
                    time.sleep(0.15)
                self.assertIn(last_status, (502, 503))
            _MockIPWebcamHandler.disconnect_after_frames = None

            # 8. Send captured image through existing CNN prediction view & check MEDIA + History
            if model_registry.ensure_loaded(silent=True):
                with tempfile.TemporaryDirectory() as tmp_media:
                    with override_settings(MEDIA_ROOT=tmp_media):
                        # CSRF-enforced check for webcam submission
                        csrf_client = Client(enforce_csrf_checks=True)
                        csrf_client.login(username="farmer_pred", password="password123")
                        csrf_client.get(reverse("predictions:dashboard"))
                        csrf_token = csrf_client.cookies["csrftoken"].value

                        img_upload = SimpleUploadedFile("ip_webcam_soil.jpg", captured_bytes, content_type="image/jpeg")
                        pred_resp = csrf_client.post(
                            reverse("predictions:detect"),
                            {"image": img_upload, "collection_method": "Mobile IP Webcam"},
                            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                            HTTP_X_CSRFTOKEN=csrf_token,
                        )
                        self.assertEqual(pred_resp.status_code, 200, pred_resp.content.decode())
                        pdata = pred_resp.json()
                        self.assertTrue(pdata["soil_type"])
                        self.assertGreater(pdata["confidence"], 0.0)
                        self.assertLessEqual(pdata["confidence"], 100.0)
                        self.assertTrue(pdata["recommended_crop"])
                        self.assertTrue(len(pdata["top_3_crops"]) >= 1)
                        self.assertEqual(pdata["collection_method"], "Mobile IP Webcam")

                        # Also test Laptop Webcam capture submission
                        laptop_img = SimpleUploadedFile(
                            "laptop_webcam_soil.jpg",
                            _make_sample_soil_jpeg((320, 240), (65, 58, 52)),
                            content_type="image/jpeg",
                        )
                        lap_resp = csrf_client.post(
                            reverse("predictions:detect"),
                            {"image": laptop_img, "collection_method": "Laptop Webcam"},
                            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                            HTTP_X_CSRFTOKEN=csrf_token,
                        )
                        self.assertEqual(lap_resp.status_code, 200)

                        # Verify DB records & original saved files in MEDIA_ROOT
                        preds = SoilPrediction.objects.filter(user=self.farmer)
                        self.assertEqual(preds.count(), 2)
                        for p in preds:
                            self.assertEqual(p.mode, SoilPrediction.Mode.IMAGE)
                            self.assertTrue(Path(p.image.path).exists())
                            self.assertIn(tmp_media, str(Path(p.image.path)))

                        # Verify History & Dashboard show webcam predictions
                        hist = self.client.get(reverse("predictions:history"))
                        self.assertEqual(hist.status_code, 200)
                        self.assertContains(hist, "Mobile IP Webcam")
                        self.assertContains(hist, "Laptop Webcam")

                        dash = self.client.get(reverse("predictions:dashboard"))
                        self.assertEqual(dash.status_code, 200)
                        self.assertContains(dash, "Mobile IP Webcam")
        finally:
            camera_manager.stop_all()
            server.shutdown()
            server.server_close()

        # Closed port returns clean connection error (server not started / unreachable)
        closed_resp = self.client.post(
            reverse("predictions:ip_camera_connect"),
            {"camera_url": f"http://127.0.0.1:{port}/video"},
        )
        self.assertIn(closed_resp.status_code, (502, 504))
        self.assertFalse(closed_resp.json()["ok"])

    def test_detect_handles_unavailable_cnn_model_gracefully(self):
        img = SimpleUploadedFile("laptop_webcam_soil.jpg", _make_sample_soil_jpeg(), content_type="image/jpeg")
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                with patch.object(
                    model_registry,
                    "predict_soil_image",
                    side_effect=RuntimeError("ML models are not loaded."),
                ):
                    resp = self.client.post(
                        reverse("predictions:detect"),
                        {"image": img, "collection_method": "Laptop Webcam"},
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                    )
                    self.assertEqual(resp.status_code, 503)
                    self.assertIn("unavailable", resp.json()["error"].lower())
                    self.assertEqual(SoilPrediction.objects.filter(user=self.farmer).count(), 0)


class AiCropAdvisoryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.farmer = User.objects.create_user(
            username="farmer_ai_adv", password="password123", role=User.Role.FARMER
        )
        self.other_farmer = User.objects.create_user(
            username="other_farmer_adv", password="password123", role=User.Role.FARMER
        )
        self.admin = User.objects.create_user(
            username="admin_ai_adv", password="password123", role=User.Role.ADMIN
        )
        self.client.login(username="farmer_ai_adv", password="password123")

    def tearDown(self):
        cache.clear()

    def _make_pred(self, crop="Rice", soil_type="Alluvial Soil", confidence=91.2, owner=None):
        return SoilPrediction.objects.create(
            user=owner or self.farmer,
            mode=SoilPrediction.Mode.IMAGE,
            soil_type=soil_type,
            crop_soil_type="Alluvial",
            confidence=confidence,
            nitrogen=92.5,
            phosphorus=44.0,
            potassium=49.0,
            ph=6.4,
            rainfall=140.0,
            temperature=27.0,
            recommended_crop=crop,
            top_crops=[
                {"crop": crop, "score": confidence, "season": "Kharif (June-November)"},
                {"crop": "Maize", "score": 41.0, "season": "Kharif/Rabi"},
            ],
            advisory={
                "fertilizer": "Apply balanced NPK and compost.",
                "irrigation": "Irrigate at critical stages.",
                "season": "Kharif (June-November).",
                "soil_notes": "Fertile topsoil.",
            },
        )

    @staticmethod
    def _sample_ai_json(fert="Typical 90-110 kg/ha N in 3 splits (depends on local conditions)."):
        return json.dumps({
            "fertilizer_plan": fert,
            "irrigation_schedule": "Maintain 2-4 cm moisture; drain before harvest.",
            "sowing_window": "Kharif: June-July depending on monsoon onset.",
            "pest_and_disease": "Watch for stem borer and leaf blast.",
            "soil_improvement_tip": "Incorporate 5-8 t/ha compost before puddling.",
            "safety_note": "Ranges vary with variety; confirm with local agriculture officer.",
            "crop_notes": [
                {
                    "crop": "Rice",
                    "fertilizer": "90-110 kg/ha N split doses",
                    "irrigation": "Alternate wetting and drying",
                    "season": "June-July",
                    "pest_watch": "Stem borer",
                }
            ],
        })

    def test_successful_structured_json_persistence_ui_and_pdf(self):
        pred = self._make_pred(crop="Rice", soil_type="Alluvial Soil", confidence=91.2)
        dirty_json = json.dumps({
            "fertilizer_plan": "<b>Apply</b> 90-110 kg/ha N in 3 splits <script>alert(1)</script> (depends on local variety).",
            "irrigation_schedule": "Irrigate every 5-7 days based on local rainfall.",
            "sowing_window": "Kharif (June-July) depending on monsoon.",
            "pest_and_disease": "Monitor stem borer and blast.",
            "soil_improvement_tip": "Add 5 t/ha well-rotted FYM.",
            "safety_note": "Typical ranges only; confirm with local agriculture officer.",
            "crop_notes": [
                {
                    "crop": "Rice",
                    "fertilizer": "90-110 kg/ha N",
                    "irrigation": "AWD schedule",
                    "season": "Kharif",
                    "pest_watch": "Stem borer",
                }
            ],
        })
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text=dirty_json)),
        ))
        sensor_payload = {
            "ok": True,
            "channel_name": "Plot Alpha",
            "status_label": "Online",
            "last_updated_display": "just now",
            "latest": {"soil_moisture": 45.0, "temperature": 27.5, "humidity": 68.0, "ph": 6.4, "N": 90, "P": 44, "K": 48, "rainfall": 135},
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_struct_key_11\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch("thingspeak.service.get_farmer_sensor_payload", return_value=sensor_payload), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                resp = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )
                # Second call for same (prediction, language) must NOT hit API again
                resp2 = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["is_ai"])
        self.assertFalse(data["cached"])
        self.assertEqual(data["label"], AI_ADVICE_LABEL)
        self.assertEqual(data["disclaimer"], AI_ADVICE_DISCLAIMER)
        self.assertEqual(data["advisory"]["model"], "gemini-3.5-flash-lite")
        self.assertEqual(data["advisory"]["language"], "en-US")
        self.assertNotIn("<script>", data["advisory"]["fertilizer_plan"])
        self.assertNotIn("<b>", data["advisory"]["fertilizer_plan"])
        self.assertIn("90-110 kg/ha N", data["advisory"]["fertilizer_plan"])

        self.assertTrue(resp2.json()["cached"])
        self.assertEqual(fake_client.models.generate_content.call_count, 1)

        # Verify JSON response_mime_type and real prompt inputs
        call_kwargs = fake_client.models.generate_content.call_args.kwargs
        self.assertEqual(call_kwargs["config"].response_mime_type, "application/json")
        self.assertIsNotNone(call_kwargs["config"].response_schema)
        prompt_sent = call_kwargs["contents"]
        self.assertIn("Rice", prompt_sent)
        self.assertIn("Alluvial Soil", prompt_sent)
        self.assertIn("91.2%", prompt_sent)
        self.assertIn("92.5", prompt_sent)
        self.assertIn("68.0%", prompt_sent)  # ThingSpeak humidity

        # Stored in prediction.advisory and visible in detail, history, admin logs, and PDF
        pred.refresh_from_db()
        self.assertIn("en-US", pred.advisory["ai_by_language"])

        detail_resp = self.client.get(reverse("predictions:detail", args=[pred.id]))
        self.assertContains(detail_resp, AI_ADVICE_LABEL)
        self.assertContains(detail_resp, "90-110 kg/ha N")
        self.assertContains(detail_resp, AI_ADVICE_DISCLAIMER)

        hist_resp = self.client.get(reverse("predictions:history"))
        self.assertContains(hist_resp, AI_ADVICE_LABEL)
        self.assertContains(hist_resp, "90-110 kg/ha N")

        pdf_resp = self.client.get(reverse("predictions:pdf_report", args=[pred.id]))
        self.assertEqual(pdf_resp.status_code, 200)
        pdf_bytes = b"".join(pdf_resp.streaming_content)
        import pdfplumber
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        self.assertIn(AI_ADVICE_LABEL, pdf_text)
        self.assertIn("90-110 kg/ha N", pdf_text)
        self.assertIn(AI_ADVICE_DISCLAIMER, pdf_text)

        self.client.logout()
        self.client.login(username="admin_ai_adv", password="password123")
        logs_resp = self.client.get(reverse("adminpanel:logs"))
        self.assertContains(logs_resp, AI_ADVICE_LABEL)
        self.assertContains(logs_resp, "90-110 kg/ha N")

    def test_invalid_json_falls_back_to_static_advisory(self):
        pred = self._make_pred()
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="{not valid json")),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_bad_json_22\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                resp = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["is_ai"])
        self.assertEqual(data["error_code"], "invalid_json")
        self.assertEqual(data["label"], AI_ADVICE_UNAVAILABLE_NOTE)
        self.assertEqual(data["static_advisory"]["fertilizer"], "Apply balanced NPK and compost.")

    def test_api_failure_falls_back_and_429_503_retries_once(self):
        pred = self._make_pred()

        class RetryableErr(Exception):
            def __init__(self, code, msg):
                super().__init__(msg)
                self.code = code

        # 503 once -> succeeds on single retry
        retry_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=[
                RetryableErr(503, "503 UNAVAILABLE"),
                SimpleNamespace(text=self._sample_ai_json("Retry worked 80-100 kg/ha N.")),
            ]),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_retry_key_33\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=retry_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_ok = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )
        self.assertTrue(r_ok.json()["is_ai"])
        self.assertEqual(retry_client.models.generate_content.call_count, 2)

        # Auth error falls back to static advisory and never leaks key
        bad_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=RetryableErr(401, "Rejected AIza_never_leak_77")),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_never_leak_77\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=bad_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_fail = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "te-IN"},
                    content_type="application/json",
                )
        self.assertEqual(r_fail.status_code, 200)
        fail_data = r_fail.json()
        self.assertFalse(fail_data["is_ai"])
        self.assertEqual(fail_data["label"], AI_ADVICE_UNAVAILABLE_NOTE)
        self.assertEqual(fail_data["static_advisory"]["fertilizer"], "Apply balanced NPK and compost.")
        self.assertNotIn("AIza_never_leak_77", str(fail_data))

    def test_language_regeneration_and_rate_limit(self):
        pred = self._make_pred()
        te_json = json.dumps({
            "fertilizer_plan": "వరి పంటకు 90-110 kg/ha నత్రజని విడతల వారీగా వేయండి.",
            "irrigation_schedule": "నీటి నిల్వ 2-4 సెం.మీ ఉంచండి.",
            "sowing_window": "ఖరీఫ్ (జూన్-జూలై).",
            "pest_and_disease": "కాండం తొలుచు పురుగు గమనించండి.",
            "soil_improvement_tip": "ఎకరాకు 5 టన్నుల కంపోస్ట్ వేయండి.",
            "safety_note": "స్థానిక వ్యవసాయ అధికారిని సంప్రదించండి.",
            "crop_notes": [],
        })
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text=te_json)),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_te_key_44\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_te = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "te-IN"},
                    content_type="application/json",
                )
        self.assertEqual(r_te.status_code, 200)
        self.assertTrue(r_te.json()["is_ai"])
        self.assertIn("వరి", r_te.json()["advisory"]["fertilizer_plan"])

        # Per-user rate limit (10/min)
        cache.set(f"soilprint:ai_advisory_rl:{self.farmer.id}", RATE_LIMIT_MAX_REQUESTS, 60)
        r_rl = self.client.post(
            reverse("predictions:ai_advisory", args=[pred.id]),
            data={"language": "hi-IN"},
            content_type="application/json",
        )
        self.assertEqual(r_rl.status_code, 429)
        self.assertFalse(r_rl.json()["is_ai"])
        self.assertEqual(r_rl.json()["error_code"], "rate_limited")

    def test_permission_check_blocks_other_user_allows_admin(self):
        pred = self._make_pred(owner=self.farmer)

        # Another farmer cannot generate for my prediction
        self.client.logout()
        self.client.login(username="other_farmer_adv", password="password123")
        r_forbidden = self.client.post(
            reverse("predictions:ai_advisory", args=[pred.id]),
            data={"language": "en-US"},
            content_type="application/json",
        )
        self.assertEqual(r_forbidden.status_code, 403)

        # Admin is allowed
        self.client.logout()
        self.client.login(username="admin_ai_adv", password="password123")
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text=self._sample_ai_json("Admin check 80-100 kg/ha N."))),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_admin_ok_55\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_admin = self.client.post(
                    reverse("predictions:ai_advisory", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )
        self.assertEqual(r_admin.status_code, 200)
        self.assertTrue(r_admin.json()["is_ai"])
