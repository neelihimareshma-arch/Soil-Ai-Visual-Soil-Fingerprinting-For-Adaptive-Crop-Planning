import io
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assistant.llm_service import build_soil_context
from predictions.ml_service import model_registry
from predictions.models import SoilPrediction
from thingspeak.models import ThingSpeakChannel
from thingspeak.rules import evaluate_sensor_alerts
from thingspeak.service import fetch_thingspeak_feeds


def _mock_ts_response(status_code=200, json_data=None, text=""):
    m = MagicMock()
    m.status_code = status_code
    m.text = text
    m.json.return_value = json_data
    return m


class ThingSpeakTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(username="ts_admin", password="password123", role=User.Role.ADMIN)
        self.farmer = User.objects.create_user(username="ts_farmer", password="password123", role=User.Role.FARMER)

    def test_channel_crud_secret_redaction_and_test_errors(self):
        self.client.login(username="ts_admin", password="password123")

        # Add channel via admin Sensors page
        resp = self.client.post(
            reverse("thingspeak:admin_sensors"),
            {
                "name": "Plot Alpha Node",
                "channel_id": "1234567",
                "read_api_key": "SECRET_READ_KEY_99",
                "owner": self.farmer.id,
                "offline_after_minutes": 5,
                "is_shared_default": False,
                "is_active": True,
                "field1": "soil_moisture",
                "field2": "temperature",
                "field3": "humidity",
                "field4": "ph",
                "field5": "N",
                "field6": "P",
                "field7": "K",
                "field8": "rainfall",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        ch = ThingSpeakChannel.objects.get(channel_id="1234567")
        # Read API key must NEVER appear in rendered HTML
        self.assertNotContains(resp, "SECRET_READ_KEY_99")
        edit_page = self.client.get(reverse("thingspeak:admin_channel_edit", args=[ch.id]))
        self.assertNotContains(edit_page, "SECRET_READ_KEY_99")

        # Wrong API key error message on Test Connection
        with patch("thingspeak.service.requests.get", return_value=_mock_ts_response(401, text="-1")):
            t_err = self.client.get(
                reverse("thingspeak:admin_channel_test", args=[ch.id]),
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(t_err.status_code, 200)
            self.assertFalse(t_err.json()["ok"])
            self.assertIn("wrong Read API Key", t_err.json()["message"])

        # Offline detection when timestamp > 5 minutes old
        old_ts = (timezone.now() - timedelta(minutes=12)).isoformat()
        with patch(
            "thingspeak.service.requests.get",
            return_value=_mock_ts_response(
                200,
                json_data={
                    "channel": {"id": 1234567, "name": "Plot Alpha"},
                    "feeds": [{"created_at": old_ts, "field1": "20.5", "field2": "38.2", "field3": "55", "field4": "5.1"}],
                },
            ),
        ):
            feed = fetch_thingspeak_feeds(
                channel_id="1234567", read_api_key="SECRET_READ_KEY_99", offline_minutes=5, use_cache=False
            )
            self.assertTrue(feed["ok"])
            self.assertFalse(feed["online"])
            self.assertIn("offline", feed["error"].lower())

        # Smart alerts check on low moisture, high temp, acidic pH
        alerts = evaluate_sensor_alerts({"soil_moisture": 18.0, "temperature": 39.0, "ph": 5.0, "N": 20.0, "P": 40.0, "K": 40.0})
        titles = " | ".join(a["title"] for a in alerts)
        self.assertIn("Low Soil Moisture", titles)
        self.assertIn("High Ambient Temperature", titles)
        self.assertIn("Acidic Soil pH", titles)

    def test_15_second_cache_and_farmer_live_prediction_and_assistant_context(self):
        ThingSpeakChannel.objects.create(
            name="Farmer Channel",
            channel_id="7654321",
            read_api_key="KEY77",
            owner=self.farmer,
            is_active=True,
        )
        now_ts = timezone.now().isoformat()
        api_payload = {
            "channel": {"id": 7654321, "name": "Farmer Channel"},
            "feeds": [
                {
                    "created_at": now_ts,
                    "entry_id": 10,
                    "field1": "44.5",
                    "field2": "27.0",
                    "field3": "65.0",
                    "field4": "6.7",
                    "field5": "88",
                    "field6": "42",
                    "field7": "45",
                    "field8": "110",
                }
            ],
        }

        with patch("thingspeak.service.requests.get", return_value=_mock_ts_response(200, json_data=api_payload)) as mget:
            f1 = fetch_thingspeak_feeds("7654321", "KEY77", results=50, use_cache=True)
            f2 = fetch_thingspeak_feeds("7654321", "KEY77", results=50, use_cache=True)
            self.assertEqual(mget.call_count, 1)  # Cached for 15s
            self.assertTrue(f1["online"])
            self.assertEqual(f2["latest"]["N"], 88.0)

            # AI Assistant context includes latest ThingSpeak sensor readings
            ctx_text, _ = build_soil_context(self.farmer)
            self.assertIn("Live ThingSpeak Sensors", ctx_text)
            self.assertIn("Moisture=44.5%", ctx_text)

            # Farmer Live Sensors page & Manual form auto-fill work
            self.client.login(username="ts_farmer", password="password123")
            live_resp = self.client.get(reverse("thingspeak:farmer_live"))
            self.assertEqual(live_resp.status_code, 200)
            self.assertContains(live_resp, "Predict crop from sensors")

            autofill_resp = self.client.get(reverse("predictions:predict") + "?autofill=1")
            self.assertEqual(autofill_resp.status_code, 200)
            self.assertContains(autofill_resp, "Auto-filled from Farmer Channel")

            if not model_registry.ensure_loaded(silent=True):
                self.skipTest("Trained ML models not present.")

            # Predict crop from sensors creates SoilPrediction with mode=THINGSPEAK
            pred_resp = self.client.post(
                reverse("thingspeak:predict_from_sensors"),
                {"soil_type": "Black"},
                follow=True,
            )
            self.assertEqual(pred_resp.status_code, 200)
            ts_pred = SoilPrediction.objects.filter(user=self.farmer, mode=SoilPrediction.Mode.THINGSPEAK).first()
            self.assertIsNotNone(ts_pred)

            # Appears in Farmer History and Admin Sensors/Prediction Logs & PDF report
            hist = self.client.get(reverse("predictions:history"))
            self.assertContains(hist, "ThingSpeak Sensor Prediction")
            self.assertEqual(self.client.get(reverse("predictions:pdf_report", args=[ts_pred.id])).status_code, 200)

            self.client.logout()
            self.client.login(username="ts_admin", password="password123")
            admin_sensors = self.client.get(reverse("thingspeak:admin_sensors"), {"farmer": str(self.farmer.id)})
            self.assertContains(admin_sensors, ts_pred.recommended_crop)
            admin_logs = self.client.get(reverse("adminpanel:logs"), {"mode": "THINGSPEAK"})
            self.assertContains(admin_logs, "ThingSpeak Sensor Prediction")

    def test_demo_mode_and_simulator_command(self):
        self.client.login(username="ts_farmer", password="password123")
        demo_resp = self.client.get(reverse("thingspeak:farmer_live") + "?demo=1")
        self.assertEqual(demo_resp.status_code, 200)
        self.assertContains(demo_resp, "Demo Data Active")

        out = io.StringIO()
        call_command("simulate_thingspeak", count=1, dry_run=True, stdout=out)
        self.assertIn("Dry-Run 1/1", out.getvalue())

        out2 = io.StringIO()
        with patch("thingspeak.management.commands.simulate_thingspeak.requests.post", return_value=_mock_ts_response(200, text="42")):
            call_command("simulate_thingspeak", write_key="WRITE123", count=1, stdout=out2)
        self.assertIn("entry #42", out2.getvalue())
