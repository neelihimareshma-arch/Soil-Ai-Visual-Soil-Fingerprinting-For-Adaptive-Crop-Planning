import io
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from accounts.models import User
from assistant.models import ChatMessage
from assistant import llm_service
from predictions.models import SoilPrediction


class AssistantTests(TestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(
            username="farmer_chat",
            email="farmer_chat@example.com",
            password="password123",
            role=User.Role.FARMER,
        )
        self.client.login(username="farmer_chat", password="password123")

    def test_chat_graceful_fallback_and_history_saved(self):
        with patch(
            "assistant.views.generate_gemini_reply",
            return_value=("Gemini quota reached. Please try again later.", "fallback", "No soil scan yet", "quota"),
        ):
            resp = self.client.post(
                reverse("assistant:chat"),
                {"message": "What fertilizer should I apply for Cotton?", "language": "en-US"},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(len(data["reply"]) > 10)
        self.assertEqual(data["error_code"], "quota")
        self.assertEqual(ChatMessage.objects.filter(user=self.farmer).count(), 2)

    def test_chat_stream_endpoint(self):
        with patch(
            "assistant.views.stream_gemini_reply",
            return_value=(iter(["Your soil pH reading is in context."]), "No soil scan yet", None),
        ):
            resp = self.client.post(
                reverse("assistant:chat_stream"),
                {"message": "Explain my soil pH", "language": "te-IN"},
            )
        self.assertEqual(resp.status_code, 200)
        body = b"".join(resp.streaming_content).decode("utf-8")
        self.assertTrue(len(body) > 10)

    def test_chat_endpoint_returns_clean_json(self):
        with patch("assistant.views.generate_gemini_reply", return_value=("A concise soil answer.", "ai_studio", "No soil scan yet", None)):
            response = self.client.post(
                reverse("assistant:chat"),
                {"message": "What should I plant?", "language": "en-US"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.json()),
            {"reply", "mode", "error_code", "context"},
        )
        self.assertEqual(response.json()["reply"], "A concise soil answer.")

    def test_client_supports_both_api_key_modes(self):
        with patch("assistant.llm_service.get_env_path", return_value=Path("missing.env")), \
             patch("google.genai.Client") as client_factory, \
             patch.object(llm_service, "_working_mode", None):
            for key, expected_mode in (("  'AIza_example_key'  ", "ai_studio"), ("AQ.example_key", "vertexai")):
                with self.subTest(mode=expected_mode), patch.dict(os.environ, {"GEMINI_API_KEY": key}, clear=True):
                    client, mode, loaded, masked = llm_service.get_gemini_client()
                    self.assertIs(client, client_factory.return_value)
                    self.assertEqual(mode, expected_mode)
                    self.assertTrue(loaded)
                    self.assertNotEqual(masked, key)
                    args = client_factory.call_args.kwargs
                    self.assertEqual(args.get("vertexai", False), expected_mode == "vertexai")
                    self.assertEqual(args["http_options"].timeout, 20000)
                    self.assertEqual(args["http_options"].retry_options.attempts, 1)
                    client_factory.reset_mock()

    def test_google_api_key_alias_is_loaded(self):
        with patch("assistant.llm_service.get_env_path", return_value=Path("missing.env")), \
             patch("google.genai.Client") as client_factory, \
             patch.object(llm_service, "_working_mode", None):
            with patch.dict(os.environ, {"GOOGLE_API_KEY": "AIza_google_alias"}, clear=True):
                _, mode, loaded, masked = llm_service.get_gemini_client()
        self.assertTrue(loaded)
        self.assertEqual(mode, "ai_studio")
        self.assertEqual(masked, "AIza...as")
        self.assertTrue(client_factory.called)

    def test_model_not_found_discovers_generate_content_flash_model(self):
        class MissingModel(Exception):
            code = 404

        model = SimpleNamespace(
            name="models/gemini-test-flash",
            supported_actions=["generateContent"],
        )
        response = SimpleNamespace(text="Hello from the fallback model.")
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=[MissingModel("old model"), response]),
            list=Mock(return_value=[model]),
        ))
        with patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "get_gemini_model_name", return_value="retired-model"), \
             patch.object(llm_service, "get_gemini_client", return_value=(fake_client, "ai_studio", True, "AIza...ey")):
            result, mode, model_name = llm_service._run_gemini_with_fallback("hello")
        self.assertEqual(result.text, response.text)
        self.assertEqual(mode, "ai_studio")
        self.assertEqual(model_name, "gemini-test-flash")
        fake_client.models.list.assert_called_once()

    def test_authentication_failure_tries_and_caches_alternate_mode(self):
        class AuthenticationError(Exception):
            code = 401

        vertex_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=AuthenticationError("unauthenticated")),
        ))
        studio_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="Connected.")),
        ))

        def fake_client(mode=None):
            if mode == "ai_studio":
                return studio_client, "ai_studio", True, "AQ.A...ey"
            return vertex_client, "vertexai", True, "AQ.A...ey"

        with patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None), \
             patch.object(llm_service, "get_gemini_model_name", return_value="gemini-test-flash"), \
             patch.object(llm_service, "get_gemini_client", side_effect=fake_client):
            response, mode, _ = llm_service._run_gemini_with_fallback("hello")
            self.assertEqual(llm_service._working_mode, "ai_studio")
        self.assertEqual(response.text, "Connected.")
        self.assertEqual(mode, "ai_studio")
        vertex_client.models.generate_content.assert_called_once()
        studio_client.models.generate_content.assert_called_once()

    def test_authentication_failure_during_model_listing_tries_alternate_mode(self):
        class MissingModel(Exception):
            code = 404

        class AuthenticationError(Exception):
            code = 401

        vertex_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=MissingModel("model not found")),
            list=Mock(side_effect=AuthenticationError("API keys are not supported by model listing")),
        ))
        studio_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="Connected.")),
        ))

        def fake_client(mode=None):
            if mode == "ai_studio":
                return studio_client, "ai_studio", True, "AQ.A...ey"
            return vertex_client, "vertexai", True, "AQ.A...ey"

        with patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None), \
             patch.object(llm_service, "get_gemini_model_name", return_value="retired-model"), \
             patch.object(llm_service, "get_gemini_client", side_effect=fake_client):
            response, mode, _ = llm_service._run_gemini_with_fallback("hello")
        self.assertEqual(response.text, "Connected.")
        self.assertEqual(mode, "ai_studio")
        vertex_client.models.list.assert_called_once()
        studio_client.models.generate_content.assert_called_once()

    def test_model_fallback_prefers_api_suggestion(self):
        suggested = SimpleNamespace(
            name="models/gemini-test-flash-lite",
            supported_actions=["generateContent"],
        )
        newest = SimpleNamespace(
            name="models/gemini-next-flash",
            supported_actions=["generateContent"],
        )
        client = SimpleNamespace(models=SimpleNamespace(list=Mock(return_value=[newest, suggested])))
        chosen = llm_service._available_generate_model(
            client,
            error=Exception("Please update to models/gemini-test-flash-lite."),
            exclude="retired-model",
        )
        self.assertEqual(chosen, "gemini-test-flash-lite")

    def test_temporary_generation_error_retries_once(self):
        class QuotaError(Exception):
            code = 429

        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=[QuotaError("quota"), QuotaError("quota")]),
        ))
        with patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "get_gemini_model_name", return_value="gemini-test-flash"), \
             patch.object(llm_service, "get_gemini_client", return_value=(fake_client, "ai_studio", True, "AIza...ey")):
            with self.assertRaises(QuotaError):
                llm_service._run_gemini_with_fallback("hello")
        self.assertEqual(fake_client.models.generate_content.call_count, 2)

    def test_gemini_error_mapping(self):
        class ApiError(Exception):
            def __init__(self, code, message="API error"):
                super().__init__(message)
                self.code = code

        cases = [
            (RuntimeError("MISSING_KEY"), "missing_key"),
            (ApiError(400), "invalid_key"),
            (ApiError(400, "model is not allowed"), "model_not_found"),
            (ApiError(401), "invalid_key"),
            (ApiError(403), "invalid_key"),
            (ApiError(403, "SERVICE_DISABLED: API has not been used in project"), "permission_denied"),
            (ApiError(429), "quota"),
            (ApiError(404), "model_not_found"),
            (ApiError(500), "busy"),
            (ApiError(503), "busy"),
            (ApiError(504, "DEADLINE_EXCEEDED"), "network"),
            (TimeoutError("timed out"), "network"),
        ]
        for error, expected in cases:
            with self.subTest(code=expected, msg=str(error)):
                code, chat_msg = llm_service._classify_error(error)
                self.assertEqual(code, expected)
                self.assertTrue(len(chat_msg) > 10)

    def test_key_loaded_from_dotenv_file_and_stripped(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text('GEMINI_API_KEY="  AIza_from_dotenv_99  "\nGEMINI_MODEL=gemini-3.5-flash-lite\n', encoding="utf-8")
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch("google.genai.Client") as client_factory, \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None), \
                 patch.dict(os.environ, {"GEMINI_API_KEY": "AIza_stale_env_key"}, clear=True):
                client, mode, loaded, masked = llm_service.get_gemini_client()
                model_name = llm_service.get_gemini_model_name()
        self.assertIs(client, client_factory.return_value)
        self.assertTrue(loaded)
        self.assertEqual(mode, "ai_studio")
        self.assertEqual(masked, "AIza...99")
        self.assertEqual(client_factory.call_args.kwargs["api_key"], "AIza_from_dotenv_99")
        self.assertEqual(model_name, "gemini-3.5-flash-lite")

    def test_model_discovery_skips_image_models_and_falls_through_busy_candidate(self):
        class MissingModel(Exception):
            code = 404

        class ServiceBusy(Exception):
            code = 503

        models_list = [
            SimpleNamespace(name="models/gemini-3.8-flash-image", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-3.8-flash", supported_actions=["generateContent"]),
            SimpleNamespace(name="models/gemini-3.5-flash-lite", supported_actions=["generateContent"]),
        ]
        ok_resp = SimpleNamespace(text="Healthy flash-lite reply.")

        def generate_side_effect(model, contents, config):
            if model == "gemini-2.0-flash":
                raise MissingModel("This model models/gemini-2.0-flash is no longer available. Use models/gemini-3.8-flash.")
            if model == "gemini-3.8-flash":
                raise ServiceBusy("503 UNAVAILABLE")
            if model == "gemini-3.5-flash-lite":
                return ok_resp
            raise AssertionError(f"Unexpected model tried: {model}")

        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=generate_side_effect),
            list=Mock(return_value=models_list),
        ))
        with patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None), \
             patch.object(llm_service, "get_gemini_model_name", return_value="gemini-2.0-flash"), \
             patch.object(llm_service, "get_gemini_client", return_value=(fake_client, "ai_studio", True, "AQ.A...lA")):
            resp, mode, model_used = llm_service._run_gemini_with_fallback("hello")
        self.assertEqual(resp.text, "Healthy flash-lite reply.")
        self.assertEqual(mode, "ai_studio")
        self.assertEqual(model_used, "gemini-3.5-flash-lite")

    def test_empty_and_blocked_response_text_none_handled_safely(self):
        blocked_resp = SimpleNamespace(text=None, prompt_feedback=SimpleNamespace(block_reason="SAFETY"))
        empty_resp = SimpleNamespace(text=None, prompt_feedback=None, candidates=[])
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=[blocked_resp, empty_resp]),
            generate_content_stream=Mock(return_value=iter([SimpleNamespace(text=None, prompt_feedback=None, candidates=[])])),
        ))
        with patch.object(llm_service, "_working_mode", "ai_studio"), \
             patch.object(llm_service, "_working_model", "gemini-3.5-flash-lite"), \
             patch.object(llm_service, "get_gemini_client", return_value=(fake_client, "ai_studio", True, "AIza...ey")):
            txt1, mode1, _, err1 = llm_service.generate_gemini_reply(self.farmer, "hi")
            txt2, mode2, _, err2 = llm_service.generate_gemini_reply(self.farmer, "hi again")
            chunks, _, err3 = llm_service.stream_gemini_reply(self.farmer, "hi stream")
            stream_txt = "".join(chunks)
        self.assertEqual((mode1, err1), ("fallback", "blocked"))
        self.assertIn("rephrasing", txt1.lower())
        self.assertEqual((mode2, err2), ("fallback", "empty"))
        self.assertIn("empty response", txt2.lower())
        self.assertIsNone(err3)
        self.assertIn("no reply text", stream_txt.lower())

    def test_chat_endpoint_end_to_end_with_mocked_genai_client_and_telugu_context(self):
        SoilPrediction.objects.create(
            user=self.farmer,
            mode=SoilPrediction.Mode.MANUAL,
            soil_type="Alluvial",
            crop_soil_type="Alluvial",
            nitrogen=90,
            phosphorus=42,
            potassium=48,
            ph=6.5,
            rainfall=110,
            temperature=28,
            recommended_crop="Rice",
            confidence=92.5,
            top_crops=[{"crop": "Rice", "score": 92.5}],
        )
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="మీ వరి పంటకు నత్రజని మరియు పొటాష్ సమతుల్యంగా వేయండి.")),
        ))
        with tempfile.TemporaryDirectory() as tmpdir, \
             self.settings(BASE_DIR=Path(tmpdir)), \
             patch.dict(os.environ, {"GEMINI_API_KEY": "AIza_end_to_end_secret_99", "GEMINI_MODEL": "gemini-3.5-flash-lite"}, clear=True), \
             patch("google.genai.Client", return_value=fake_client), \
             patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None):
            resp = self.client.post(
                reverse("assistant:chat"),
                data={"message": "నా నేలకు ఏ ఎరువులు వేయాలి?", "language": "te-IN"},
                content_type="application/json",
            )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(set(payload.keys()), {"reply", "mode", "error_code", "context"})
        self.assertIsNone(payload["error_code"])
        self.assertEqual(payload["mode"], "ai_studio")
        self.assertIn("వరి", payload["reply"])
        self.assertIn("Alluvial", payload["context"])
        self.assertEqual(ChatMessage.objects.filter(user=self.farmer).count(), 2)
        call_cfg = fake_client.models.generate_content.call_args.kwargs["config"]
        self.assertIn("Telugu", call_cfg.system_instruction)
        self.assertIn("Alluvial", call_cfg.system_instruction)

    def test_check_gemini_command_success_and_failure_redacts_key(self):
        fake_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(return_value=SimpleNamespace(text="Hello farmer!")),
        ))
        out = io.StringIO()
        with patch("assistant.llm_service.get_env_path", return_value=Path("missing.env")), \
             patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.secret_test_key_77", "GEMINI_MODEL": "gemini-3.5-flash-lite"}, clear=True), \
             patch("google.genai.Client", return_value=fake_client), \
             patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None):
            call_command("check_gemini", stdout=out)
        output = out.getvalue()
        self.assertIn("Key loaded     : True (AQ.s...77)", output)
        self.assertNotIn("AQ.secret_test_key_77", output)
        self.assertIn("Client mode    : vertexai", output)
        self.assertIn("Working model  : gemini-3.5-flash-lite", output)
        self.assertIn("Test reply     : Hello farmer!", output)

        class FakeAuthError(Exception):
            code = 401

        bad_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=FakeAuthError("Bad key AIza_leak_test_88")),
        ))
        out_fail = io.StringIO()
        err_fail = io.StringIO()
        with patch("assistant.llm_service.get_env_path", return_value=Path("missing.env")), \
             patch.dict(os.environ, {"GEMINI_API_KEY": "AIza_leak_test_88", "GEMINI_MODEL": "gemini-3.5-flash-lite"}, clear=True), \
             patch("google.genai.Client", return_value=bad_client), \
             patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None):
            with self.assertRaises(CommandError):
                call_command("check_gemini", stdout=out_fail, stderr=err_fail)
        err_text = err_fail.getvalue()
        self.assertIn("FakeAuthError", err_text)
        self.assertNotIn("AIza_leak_test_88", err_text)
        self.assertIn("[REDACTED]", err_text)

    def test_stream_preserves_chunk_spaces_and_keeps_client_alive_until_finished(self):
        import weakref

        class LiveStreamClient:
            def __init__(self):
                self.closed = False
                self.models = self

            def generate_content_stream(self, model, contents, config):
                client_ref = self

                def _chunks():
                    yield SimpleNamespace(text="Soil health")
                    if client_ref.closed:
                        raise RuntimeError("Client closed prematurely")
                    yield SimpleNamespace(text=" is good.")

                return _chunks()

            def close(self):
                self.closed = True

        refs = []

        def make_client(**kwargs):
            client = LiveStreamClient()
            refs.append(weakref.ref(client))
            return client

        with tempfile.TemporaryDirectory() as tmpdir, \
             self.settings(BASE_DIR=Path(tmpdir)), \
             patch.dict(os.environ, {"GEMINI_API_KEY": "AIza_stream_test_11", "GEMINI_MODEL": "gemini-3.5-flash-lite"}, clear=True), \
             patch("google.genai.Client", side_effect=make_client), \
             patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None):
            chunk_iter, _, err_code = llm_service.stream_gemini_reply(self.farmer, "How is my soil?")
            self.assertIsNone(err_code)
            self.assertIsNotNone(refs[0]())
            self.assertFalse(refs[0]().closed)
            text = "".join(chunk_iter)
        self.assertEqual(text, "Soil health is good.")
        self.assertTrue(refs[0]() is None or refs[0]().closed)

    def test_two_keys_primary_success(self):
        calls = []

        def make_client(**kwargs):
            calls.append(kwargs["api_key"])
            return SimpleNamespace(models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text="Primary key worked.")),
            ))

        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "GEMINI_API_KEY=AIza_primary_ok_11\nGEMINI_API_KEY_2=AIza_backup_unused_22\nGEMINI_MODEL=gemini-3.5-flash-lite\n",
                encoding="utf-8",
            )
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", side_effect=make_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                reply, mode, _, err_code = llm_service.generate_gemini_reply(self.farmer, "Which crop?", "en-US")
        self.assertEqual(reply, "Primary key worked.")
        self.assertEqual(mode, "ai_studio")
        self.assertIsNone(err_code)
        self.assertEqual(calls, ["AIza_primary_ok_11"])

    def test_two_keys_primary_fails_auth_or_quota_then_backup_succeeds(self):
        class QuotaError(Exception):
            code = 429

        class AuthError(Exception):
            code = 401

        for exc_cls in (QuotaError, AuthError):
            with self.subTest(error=exc_cls.__name__):
                calls = []

                def make_client(**kwargs):
                    key = kwargs["api_key"]
                    calls.append(key)
                    if key == "AIza_primary_bad_11":
                        return SimpleNamespace(models=SimpleNamespace(
                            generate_content=Mock(side_effect=exc_cls("primary rejected")),
                        ))
                    return SimpleNamespace(models=SimpleNamespace(
                        generate_content=Mock(return_value=SimpleNamespace(text="Backup key succeeded.")),
                    ))

                with tempfile.TemporaryDirectory() as tmpdir:
                    env_file = Path(tmpdir) / ".env"
                    env_file.write_text(
                        "GEMINI_API_KEY=AIza_primary_bad_11\nGEMINI_API_KEY_2=AIza_backup_good_22\nGEMINI_MODEL=gemini-3.5-flash-lite\n",
                        encoding="utf-8",
                    )
                    with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                         patch.dict(os.environ, {}, clear=True), \
                         patch("google.genai.Client", side_effect=make_client), \
                         patch.object(llm_service, "_working_mode", None), \
                         patch.object(llm_service, "_working_model", None), \
                         patch.object(llm_service, "_working_key_fingerprint", None):
                        reply, mode, _, err_code = llm_service.generate_gemini_reply(self.farmer, "Crop advice?", "en-US")
                self.assertEqual(reply, "Backup key succeeded.")
                self.assertEqual(mode, "ai_studio")
                self.assertIsNone(err_code)
                self.assertIn("AIza_primary_bad_11", calls)
                self.assertIn("AIza_backup_good_22", calls)

    def test_two_keys_audio_transcription_uses_backup_on_primary_failure(self):
        class QuotaError(Exception):
            code = 429

        calls = []

        def make_client(**kwargs):
            key = kwargs["api_key"]
            calls.append(key)
            if key == "AIza_audio_primary_11":
                return SimpleNamespace(models=SimpleNamespace(
                    generate_content=Mock(side_effect=QuotaError("quota exceeded")),
                ))
            return SimpleNamespace(models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text="నా నేలకు ఏ పంట వేయాలి?")),
            ))

        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "GEMINI_API_KEY=AIza_audio_primary_11\nGEMINI_API_KEY_2=AIza_audio_backup_22\nGEMINI_MODEL=gemini-3.5-flash-lite\n",
                encoding="utf-8",
            )
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", side_effect=make_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                transcript, err = llm_service.transcribe_audio_with_gemini(b"fake-audio-bytes", preferred_lang="te-IN")
        self.assertIsNone(err)
        self.assertIn("పంట", transcript)
        self.assertEqual(calls, ["AIza_audio_primary_11", "AIza_audio_backup_22"])

    def test_both_keys_fail_returns_static_offline_answer_and_clean_json(self):
        SoilPrediction.objects.create(
            user=self.farmer,
            mode=SoilPrediction.Mode.IMAGE,
            soil_type="Black Soil",
            crop_soil_type="Black",
            nitrogen=72,
            phosphorus=38,
            potassium=46,
            ph=7.4,
            rainfall=78,
            temperature=28,
            recommended_crop="Cotton",
            confidence=91.4,
            top_crops=[
                {"crop": "Cotton", "score": 91.4, "season": "Kharif"},
                {"crop": "Sorghum", "score": 78.2, "season": "Kharif/Rabi"},
            ],
            advisory={
                "fertilizer": "Apply 80-100 kg/ha N in 3 splits.",
                "irrigation": "Drip irrigation at squaring and boll development.",
                "season": "Kharif (April-December).",
                "soil_notes": "Deep clay-rich vertisol.",
            },
        )

        class AuthError(Exception):
            code = 401

        bad_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=AuthError("bad key")),
            generate_content_stream=Mock(side_effect=AuthError("bad key")),
        ))

        sensor_payload = {
            "ok": True,
            "channel_name": "Plot 1",
            "status_label": "Online",
            "last_updated_display": "just now",
            "latest": {"soil_moisture": 48.2, "temperature": 29.0, "humidity": 61.0, "ph": 7.3, "N": 70, "P": 38, "K": 45, "rainfall": 80},
        }

        with tempfile.TemporaryDirectory() as tmpdir, \
             patch("assistant.llm_service.get_env_path", return_value=Path(tmpdir) / "missing.env"), \
             patch.dict(os.environ, {"GEMINI_API_KEY": "AIza_bad_11", "GEMINI_API_KEY_2": "AIza_bad_22"}, clear=True), \
             patch("google.genai.Client", return_value=bad_client), \
             patch("thingspeak.service.get_farmer_sensor_payload", return_value=sensor_payload), \
             patch.object(llm_service, "_working_mode", None), \
             patch.object(llm_service, "_working_model", None), \
             patch.object(llm_service, "_working_key_fingerprint", None):
            resp_en = self.client.post(
                reverse("assistant:chat"),
                data={"message": "Which crop should I grow?", "language": "en-US"},
                content_type="application/json",
            )
            self.assertEqual(resp_en.status_code, 200)
            data_en = resp_en.json()
            self.assertEqual(set(data_en.keys()), {"reply", "mode", "error_code", "context"})
            self.assertEqual(data_en["mode"], "offline")
            self.assertEqual(data_en["error_code"], "invalid_key")
            self.assertIn("Black Soil", data_en["reply"])
            self.assertIn("Cotton", data_en["reply"])
            self.assertIn("91.4%", data_en["reply"])

            resp_te = self.client.post(
                reverse("assistant:chat"),
                data={"message": "ఏ ఎరువులు వేయాలి?", "language": "te-IN"},
                content_type="application/json",
            )
            self.assertEqual(resp_te.status_code, 200)
            data_te = resp_te.json()
            self.assertEqual(data_te["mode"], "offline")
            self.assertIn("Cotton", data_te["reply"])
            self.assertIn("80-100 kg/ha N", data_te["reply"])

            resp_hi = self.client.post(
                reverse("assistant:chat"),
                data={"message": "सिंचाई की योजना बताएं", "language": "hi-IN"},
                content_type="application/json",
            )
            self.assertEqual(resp_hi.status_code, 200)
            self.assertIn("Drip irrigation", resp_hi.json()["reply"])

            resp_ta = self.client.post(
                reverse("assistant:chat"),
                data={"message": "What is my soil pH?", "language": "ta-IN"},
                content_type="application/json",
            )
            self.assertEqual(resp_ta.status_code, 200)
            self.assertIn("English, Telugu, and Hindi", resp_ta.json()["reply"])
            self.assertIn("7.40", resp_ta.json()["reply"])

            stream_resp = self.client.post(
                reverse("assistant:chat_stream"),
                data={"message": "How to use the app?", "language": "en-US"},
                content_type="application/json",
            )
            self.assertEqual(stream_resp.status_code, 200)
            self.assertEqual(stream_resp["X-AI-Mode"], "offline")
            stream_body = b"".join(stream_resp.streaming_content).decode("utf-8")
            self.assertIn("Detect Soil", stream_body)

    def test_check_gemini_masks_both_keys_and_redacts_backup_secret(self):
        class FakeAuthError(Exception):
            code = 401

        bad_client = SimpleNamespace(models=SimpleNamespace(
            generate_content=Mock(side_effect=FakeAuthError("Bad backup key AIza_backup_secret_77")),
        ))
        out = io.StringIO()
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "GEMINI_API_KEY=AIza_primary_secret_11\nGEMINI_API_KEY_2=AIza_backup_secret_77\nGEMINI_MODEL=gemini-3.5-flash-lite\n",
                encoding="utf-8",
            )
            with patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch("google.genai.Client", return_value=bad_client), \
                 patch.object(llm_service, "_working_mode", None), \
                 patch.object(llm_service, "_working_model", None), \
                 patch.object(llm_service, "_working_key_fingerprint", None):
                with self.assertRaises(CommandError):
                    call_command("check_gemini", stdout=out, stderr=err)
        out_txt = out.getvalue()
        err_txt = err.getvalue()
        self.assertIn("Key loaded     : True (AIza...11)", out_txt)
        self.assertIn("Backup key     : True (AIza...77)", out_txt)
        self.assertNotIn("AIza_primary_secret_11", out_txt + err_txt)
        self.assertNotIn("AIza_backup_secret_77", out_txt + err_txt)

    def test_debug_status_badge_and_static_result_pages(self):
        pred = SoilPrediction.objects.create(
            user=self.farmer,
            mode=SoilPrediction.Mode.IMAGE,
            soil_type="Alluvial Soil",
            crop_soil_type="Alluvial",
            confidence=89.5,
            recommended_crop="Rice",
            top_crops=[{"crop": "Rice", "score": 89.5, "season": "Kharif"}],
            advisory={"fertilizer": "NPK", "irrigation": "AWD", "season": "Kharif"},
            fingerprint={
                "dominant_colors": [{"hex": "#8b6d5c", "label": "Earthy", "percentage": 60.0}],
                "class_probabilities": {"Alluvial Soil": 89.5, "Black Soil": 10.5},
                "radar": {"labels": ["Moisture Retention", "Organic Carbon"], "scores": [65.0, 52.0]},
            },
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("", encoding="utf-8")
            with self.settings(DEBUG=True), \
                 patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True):
                det = self.client.get(reverse("predictions:detect"))
                self.assertEqual(det.status_code, 200)
                self.assertContains(det, "Offline mode")
                self.assertNotContains(det, "scan-laser")
                self.assertNotContains(det, "confetti")

                detail = self.client.get(reverse("predictions:detail", args=[pred.id]))
                self.assertEqual(detail.status_code, 200)
                self.assertContains(detail, "animation: false")
                self.assertNotContains(detail, "scan-laser")

            env_file.write_text("GEMINI_API_KEY=AIza_present_key_99\n", encoding="utf-8")
            with self.settings(DEBUG=True), \
                 patch("assistant.llm_service.get_env_path", return_value=env_file), \
                 patch.dict(os.environ, {}, clear=True):
                det_live = self.client.get(reverse("predictions:detect"))
                self.assertContains(det_live, "AI connected")
                self.assertNotContains(det_live, "AIza_present_key_99")
