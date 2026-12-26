import ast
import io
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from docx import Document as DocxDocument
from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from adminpanel.models import AdminActivityLog, DatasetCollection, DatasetFile
from predictions.models import SoilPrediction


class AdminDashboardAndDatasetsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="admin_dash_test", password="password123", role=User.Role.ADMIN
        )
        self.farmer = User.objects.create_user(
            username="farmer_dash_test", password="password123", role=User.Role.FARMER
        )

    @staticmethod
    def _make_jpeg(rgb: tuple[int, int, int], size: tuple[int, int] = (96, 96), seed: int = 1) -> bytes:
        im = Image.new("RGB", size, color=rgb)
        patch_c = ((rgb[0] + seed * 17) % 255, (rgb[1] + seed * 31) % 255, (rgb[2] + seed * 43) % 255)
        for x in range(min(24, size[0])):
            for y in range(min(24, size[1])):
                im.putpixel((x, y), patch_c)
        buf = io.BytesIO()
        im.save(buf, format="JPEG")
        return buf.getvalue()

    @staticmethod
    def _make_pdf(text: str) -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        c.drawString(72, 720, text)
        c.showPage()
        c.save()
        return buf.getvalue()

    @staticmethod
    def _make_docx(para: str, table_rows: list[list[str]]) -> bytes:
        buf = io.BytesIO()
        doc = DocxDocument()
        doc.add_paragraph(para)
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val
        doc.save(buf)
        return buf.getvalue()

    def test_admin_login_lands_on_dashboard_and_empty_db_renders_cleanly(self):
        login_resp = self.client.post(
            reverse("adminpanel:login"),
            {"username": "admin_dash_test", "password": "password123"},
        )
        self.assertEqual(login_resp.status_code, 302)
        self.assertEqual(login_resp.url, reverse("adminpanel:dashboard"))

        # Empty DB dashboard must render cleanly and hide Soil Distribution chart
        self.client.login(username="admin_dash_test", password="password123")
        dash = self.client.get(reverse("adminpanel:dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "No soil type predictions yet.")
        self.assertNotContains(dash, '<canvas id="adminSoilChart">')
        self.assertNotContains(dash, "Train Model")

        # Verify sidebar link order: Dashboard -> Sensors -> Datasets -> Users -> Prediction Logs -> Profile
        html = dash.content.decode("utf-8")
        order = [
            html.index("Admin Dashboard"),
            html.index("Sensors (ThingSpeak)"),
            html.index(">Datasets<"),
            html.index(">Users<"),
            html.index("Prediction Logs"),
            html.index(">Profile<"),
        ]
        self.assertEqual(order, sorted(order))

    def test_dashboard_with_real_predictions_renders_charts(self):
        SoilPrediction.objects.create(
            user=self.farmer,
            mode=SoilPrediction.Mode.IMAGE,
            soil_type="Black Soil",
            crop_soil_type="Black",
            confidence=92.0,
            recommended_crop="Cotton",
        )
        SoilPrediction.objects.create(
            user=self.farmer,
            mode=SoilPrediction.Mode.THINGSPEAK,
            soil_type="Red Soil",
            crop_soil_type="Red",
            confidence=84.0,
            recommended_crop="Groundnut",
        )
        self.client.login(username="admin_dash_test", password="password123")
        dash = self.client.get(reverse("adminpanel:dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, '<canvas id="adminSoilChart">')
        self.assertContains(dash, '<canvas id="adminCropChart">')
        self.assertContains(dash, '<canvas id="adminModeChart">')
        self.assertContains(dash, "Cotton")

    def test_no_ml_training_imports_in_web_apps(self):
        forbidden = ("ml.train_soil_model", "ml.train_crop_model", "ml.evaluate")
        for app in ("accounts", "adminpanel", "assistant", "predictions", "soilprint", "thingspeak"):
            for py_file in (Path(settings.BASE_DIR) / app).rglob("*.py"):
                if "management" in py_file.parts or "migrations" in py_file.parts or py_file.name == "tests.py":
                    continue
                txt = py_file.read_text(encoding="utf-8")
                self.assertNotIn("train_all_models", txt)
                tree = ast.parse(txt)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module:
                        for mod in forbidden:
                            self.assertFalse(node.module.startswith(mod), f"{py_file} imports {node.module}")

    def test_folder_zip_doc_upload_browse_preview_delete_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            media_root = Path(tmp)
            with override_settings(MEDIA_ROOT=media_root):
                self.client.login(username="admin_dash_test", password="password123")

                # 1. Chunked folder upload (2 classes + 1 duplicate + 1 tiny + 1 path traversal)
                init = self.client.post(
                    reverse("adminpanel:dataset_upload_init"),
                    {"dataset_name": "Kharif Folder Set", "source": "Field photos", "notes": "Plot A"},
                )
                self.assertEqual(init.status_code, 200)
                ds_id = init.json()["dataset_id"]

                f_black1 = SimpleUploadedFile("b1.jpg", self._make_jpeg((35, 32, 30), seed=1), content_type="image/jpeg")
                f_black_dup = SimpleUploadedFile("bdup.jpg", self._make_jpeg((35, 32, 30), seed=1), content_type="image/jpeg")
                f_red1 = SimpleUploadedFile("r1.jpg", self._make_jpeg((140, 60, 45), seed=2), content_type="image/jpeg")
                f_tiny = SimpleUploadedFile("tiny.jpg", self._make_jpeg((90, 90, 90), size=(32, 32), seed=3), content_type="image/jpeg")
                f_bad = SimpleUploadedFile("evil.jpg", self._make_jpeg((90, 90, 90), seed=4), content_type="image/jpeg")

                chunk = self.client.post(
                    reverse("adminpanel:dataset_upload_chunk", args=[ds_id]),
                    {
                        "doc_category": "Soil test report",
                        "files": [f_black1, f_black_dup, f_red1, f_tiny, f_bad],
                        "rel_paths": [
                            "RootFolder/Black Soil/b1.jpg",
                            "RootFolder/Black Soil/bdup.jpg",
                            "RootFolder/Red Soil/r1.jpg",
                            "RootFolder/Red Soil/tiny.jpg",
                            "../evil.jpg",
                        ],
                    },
                )
                self.assertEqual(chunk.status_code, 200)
                cdata = chunk.json()
                self.assertEqual(cdata["added_count"], 2)
                self.assertEqual(cdata["skipped_count"], 3)

                fin = self.client.post(
                    reverse("adminpanel:dataset_upload_finish", args=[ds_id]),
                    {"cancelled": "0", "skipped_count": "3"},
                )
                self.assertEqual(fin.status_code, 200)
                self.assertTrue(fin.json()["ok"])

                ds = DatasetCollection.objects.get(pk=ds_id)
                self.assertEqual(ds.class_counts, {"Black": 1, "Red": 1})
                black_file = ds.files.get(class_name="Black")
                self.assertTrue((media_root / black_file.stored_path).is_file())
                # Direct /media/datasets/ URL blocked
                self.assertEqual(self.client.get(f"/media/{black_file.stored_path}").status_code, 404)

                # Authenticated browse, preview, and download work
                self.assertEqual(self.client.get(reverse("adminpanel:dataset_detail", args=[ds.id])).status_code, 200)
                self.assertEqual(self.client.get(reverse("adminpanel:dataset_file_preview", args=[black_file.id])).status_code, 200)
                srv = self.client.get(reverse("adminpanel:dataset_file_serve", args=[black_file.id]) + "?download=1")
                self.assertEqual(srv.status_code, 200)
                srv.close()

                # 2. ZIP upload
                zbuf = io.BytesIO()
                with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("Alluvial/a1.jpg", self._make_jpeg((160, 145, 120), seed=10))
                    zf.writestr("Laterite/l1.jpg", self._make_jpeg((160, 80, 50), seed=11))
                    zf.writestr("../zipslip.jpg", self._make_jpeg((10, 10, 10), seed=12))
                up_zip = SimpleUploadedFile("soil_set.zip", zbuf.getvalue(), content_type="application/zip")

                with patch("ml.train_soil_model.train") as mock_train:
                    zip_resp = self.client.post(
                        reverse("adminpanel:datasets"),
                        {"dataset_name": "Zip Batch", "source": "Lab samples", "dataset_zip": up_zip},
                        follow=True,
                    )
                    self.assertEqual(zip_resp.status_code, 200)
                    mock_train.assert_not_called()
                zip_ds = DatasetCollection.objects.get(name="Zip Batch")
                self.assertEqual(zip_ds.class_counts, {"Alluvial": 1, "Laterite": 1})

                # 3. PDF & DOCX upload with preview and text search
                pdf_up = SimpleUploadedFile(
                    "report.pdf",
                    self._make_pdf("LabPdfToken99 Nitrogen 78"),
                    content_type="application/pdf",
                )
                docx_up = SimpleUploadedFile(
                    "survey.docx",
                    self._make_docx("Field Notes", [["Nutrient", "Reading"], ["Potash", "WordTableToken88"]]),
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
                doc_resp = self.client.post(
                    reverse("adminpanel:datasets"),
                    {
                        "dataset_name": "Lab Docs",
                        "source": "Mixed",
                        "doc_category": "Lab analysis",
                        "files": [pdf_up, docx_up],
                    },
                    follow=True,
                )
                self.assertEqual(doc_resp.status_code, 200)
                doc_ds = DatasetCollection.objects.get(name="Lab Docs")
                pdf_rec = doc_ds.files.get(file_kind=DatasetFile.Kind.PDF)
                word_rec = doc_ds.files.get(file_kind=DatasetFile.Kind.WORD)
                self.assertContains(self.client.get(reverse("adminpanel:dataset_file_preview", args=[pdf_rec.id])), "<iframe")
                self.assertContains(self.client.get(reverse("adminpanel:dataset_file_preview", args=[word_rec.id])), "WordTableToken88")

                # Delete file -> delete class -> delete dataset -> verify audit logs
                self.client.post(reverse("adminpanel:dataset_delete_file", args=[pdf_rec.id]), follow=True)
                self.client.post(reverse("adminpanel:dataset_delete_class", args=[ds.id, "Black"]), follow=True)
                self.client.post(reverse("adminpanel:dataset_delete", args=[zip_ds.id]), follow=True)
                self.assertTrue(AdminActivityLog.objects.filter(action=AdminActivityLog.Action.DATASET_UPLOAD).exists())
                self.assertTrue(AdminActivityLog.objects.filter(action=AdminActivityLog.Action.FILE_DELETE).exists())
                self.assertTrue(AdminActivityLog.objects.filter(action=AdminActivityLog.Action.CLASS_DELETE).exists())
                self.assertTrue(AdminActivityLog.objects.filter(action=AdminActivityLog.Action.DATASET_DELETE).exists())

    def test_farmer_and_sensors_and_ai_assistant_work(self):
        self.client.login(username="farmer_dash_test", password="password123")
        self.assertEqual(self.client.get(reverse("predictions:dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("predictions:detect")).status_code, 200)
        self.assertEqual(self.client.get(reverse("thingspeak:farmer_live") + "?demo=1").status_code, 200)
        with patch(
            "assistant.views.generate_gemini_reply",
            return_value=("Consider your soil test and local season before choosing a crop.", "fallback", "No soil scan yet", None),
        ):
            chat = self.client.post(
                reverse("assistant:chat"),
                data={"message": "What crops fit loamy soil?"},
                content_type="application/json",
            )
        self.assertEqual(chat.status_code, 200)
