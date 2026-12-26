import io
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
from predictions.advisory_service import get_ai_crop_advisory, is_crop_in_static_advisory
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
        self.client.login(username="farmer_ai_adv", password="password123")

    def tearDown(self):
        cache.clear()

    def _make_pred(self, crop="Rice", soil_type="Alluvial Soil", confidence=91.2):
        return SoilPrediction.objects.create(
            user=self.farmer,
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
            top_crops=[{"crop": crop, "score": confidence, "season": "Kharif (June-November)"}],
            advisory={
                "fertilizer": "Apply balanced NPK and compost.",
                "irrigation": "Irrigate at critical stages.",
                "season": "Kharif (June-November).",
                "soil_notes": "Fertile topsoil.",
            },
        )

    def test_static_crop_does_not_call_gemini_automatically(self):
        self.assertTrue(is_crop_in_static_advisory("Rice"))
        pred = self._make_pred(crop="Rice")

        with patch("google.genai.Client") as client_factory:
            res = get_ai_crop_advisory(pred, language="en-US", force_ai=False)
            detail = self.client.get(reverse("predictions:detail", args=[pred.id]))

        self.assertFalse(res["is_ai"])
        self.assertEqual(res["source"], "static")
        client_factory.assert_not_called()
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Get detailed AI advice")
        self.assertContains(detail, "Apply balanced NPK and compost.")

    def test_uncovered_crop_calls_gemini_and_caches_per_crop_soil_language(self):
        self.assertFalse(is_crop_in_static_advisory("Coffee"))
        pred = self._make_pred(crop="Coffee", soil_type="Laterite Soil", confidence=86.4)

        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(
                text="**Fertilizer:** Apply 60:40:40 NPK with compost.\nIrrigation: Drip twice weekly.\nSeason: Monsoon."
            )),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_test_advisory_11\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                res1 = get_ai_crop_advisory(pred, language="en-US", force_ai=False)
                # Second call for same (crop, soil_type, language) must hit cache
                res2 = get_ai_crop_advisory(pred, language="en-US", force_ai=False)
                detail = self.client.get(reverse("predictions:detail", args=[pred.id]))

        self.assertTrue(res1["is_ai"])
        self.assertFalse(res1["cached"])
        self.assertEqual(res1["label"], "AI-generated advice")
        self.assertNotIn("**", res1["advice_text"])
        self.assertTrue(res2["is_ai"])
        self.assertTrue(res2["cached"])
        self.assertEqual(fake_client.models.generate_content.call_count, 1)

        prompt_sent = fake_client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("Coffee", prompt_sent)
        self.assertIn("Laterite Soil", prompt_sent)
        self.assertIn("86.4%", prompt_sent)
        self.assertIn("92.5", prompt_sent)
        self.assertIn("6.40", prompt_sent)
        self.assertIn("Apply balanced NPK and compost.", prompt_sent)
        self.assertIn("English", prompt_sent)

        self.assertContains(detail, "AI-generated advice")
        self.assertNotContains(detail, "AIza_test_advisory_11")

    def test_button_endpoint_uses_language_caches_and_falls_back_on_error(self):
        pred = self._make_pred(crop="Rice", soil_type="Black Soil", confidence=90.0)

        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=[
                SimpleNamespace(text="వరి పంటకు సమతుల్య ఎరువులు మరియు తగినంత నీరు అందించండి."),
                SimpleNamespace(text="धान की फसल के लिए संतुलित खाद और सिंचाई करें।"),
            ]),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_btn_secret_22\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_te_1 = self.client.post(
                    reverse("predictions:ai_advice", args=[pred.id]),
                    data={"language": "te-IN"},
                    content_type="application/json",
                )
                r_te_2 = self.client.post(
                    reverse("predictions:ai_advice", args=[pred.id]),
                    data={"language": "te-IN"},
                    content_type="application/json",
                )
                r_hi = self.client.post(
                    reverse("predictions:ai_advice", args=[pred.id]),
                    data={"language": "hi-IN"},
                    content_type="application/json",
                )

        self.assertEqual(r_te_1.status_code, 200)
        self.assertTrue(r_te_1.json()["is_ai"])
        self.assertFalse(r_te_1.json()["cached"])
        self.assertEqual(r_te_1.json()["label"], "AI-generated advice")
        self.assertIn("వరి", r_te_1.json()["advice_text"])

        self.assertTrue(r_te_2.json()["cached"])
        self.assertEqual(r_te_2.json()["advice_text"], r_te_1.json()["advice_text"])

        self.assertTrue(r_hi.json()["is_ai"])
        self.assertFalse(r_hi.json()["cached"])
        self.assertIn("धान", r_hi.json()["advice_text"])
        self.assertEqual(fake_client.models.generate_content.call_count, 2)

        # API failure must fall back to static advisory cleanly without leaking key
        cache.clear()
        class AuthErr(Exception):
            code = 401

        bad_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=AuthErr("Bad key AIza_secret_never_leak_99")),
        ))
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_secret_never_leak_99\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=bad_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                r_fail = self.client.post(
                    reverse("predictions:ai_advice", args=[pred.id]),
                    data={"language": "en-US"},
                    content_type="application/json",
                )
        self.assertEqual(r_fail.status_code, 200)
        fail_data = r_fail.json()
        self.assertFalse(fail_data["is_ai"])
        self.assertIn("Apply balanced NPK and compost.", fail_data["advice_text"])
        self.assertNotIn("AIza_secret_never_leak_99", str(fail_data))

    def test_detect_ajax_returns_ai_advice_for_uncovered_crop(self):
        img = SimpleUploadedFile("soil_detect.jpg", _make_sample_soil_jpeg(), content_type="image/jpeg")
        ml_res = {
            "soil_type": "Red Soil",
            "crop_soil_type": "Red",
            "confidence": 87.5,
            "params": {"nitrogen": 60.0, "phosphorus": 40.0, "potassium": 42.0, "ph": 6.2, "rainfall": 110.0, "temperature": 25.0},
            "recommended_crop": "Coffee",
            "top_3_crops": [{"crop": "Coffee", "score": 87.5, "season": "Kharif"}],
            "fingerprint": {"dominant_colors": [], "glcm": {}, "radar": {"labels": [], "scores": []}},
            "advisory": {"fertilizer": "Static fert", "irrigation": "Static irr", "season": "Static season"},
        }
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="Coffee thrives in well-drained Red Soil with shade.")),
        ))
        with tempfile.TemporaryDirectory() as tmp_media, \
             tempfile.TemporaryDirectory() as tmp_env, \
             override_settings(MEDIA_ROOT=tmp_media):
            env_file = Path(tmp_env) / ".env"
            env_file.write_text("GEMINI_API_KEY=AIza_detect_key_33\nGEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")
            with patch.object(model_registry, "predict_soil_image", return_value=ml_res), \
                 patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=fake_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                resp = self.client.post(
                    reverse("predictions:detect"),
                    {"image": img, "collection_method": "Image Upload", "language": "en-US"},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload["ai_advisory"]["is_ai"])
        self.assertEqual(payload["ai_advisory"]["label"], "AI-generated advice")
        self.assertIn("Coffee thrives", payload["ai_advisory"]["advice_text"])
        self.assertTrue(payload["ai_advice_url"].endswith("/ai-advice/"))
