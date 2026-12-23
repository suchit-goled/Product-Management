import io
import json
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
from PIL import Image, ImageDraw

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app
from config import Config
import database
from services import cache_service, gemini_service, image_service, ocr_service


def _extract_csrf_from_html(html_text: str) -> str:
    m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html_text)
    return m.group(1) if m else ""


def _build_synthetic_label_png(lines=None, size=(720, 420)) -> bytes:
    img = Image.new("RGB", size, (248, 250, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([24, 24, size[0] - 24, size[1] - 24], outline=(30, 58, 138), width=4)
    y = 60
    for txt in (lines or ["SONIC-X900", "Price: $149.99", "200 x 120 x 45 mm", "CE Certified"]):
        draw.text((54, y), txt, fill=(15, 23, 42))
        y += 56
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class CatalogUpgradesTestSuite(unittest.TestCase):
    """Tests for AI/OCR grounding, OpenCV metrics, pagination, taxonomy, branding, exports, RBAC, and health."""

    UA = "CatalogUpgradeTestAgent/2.4"

    @classmethod
    def setUpClass(cls):
        database.init_db()
        cls.orig_branding = database.get_catalog_branding()
        cls.temp_user_ids = []
        cls.temp_product_ids = []
        cls.temp_files = []

        cls.users = {}
        for role_key, role_name in (("admin", "admin"), ("editor", "editor"), ("buyer", "viewer")):
            uname = f"test_{role_key}_240"
            email = f"test_{role_key}_240@example.org"
            pwd = f"Str0ng!Pass_{role_key}_240"
            with database._db_session() as conn:
                existing = conn.execute("SELECT id FROM users WHERE username = ? OR email = ?", (uname, email)).fetchone()
                if existing:
                    cache_service.revoke_all_user_sessions(int(existing["id"]))
                    conn.execute("DELETE FROM users WHERE id = ?", (existing["id"],))
                    conn.commit()
            res = database.create_user(uname, email, pwd, allow_elevated_role=role_name, is_verified=1)
            if not res.get("success"):
                raise RuntimeError(f"Failed creating test user {uname}: {res}")
            uid = res["user_id"]
            cls.temp_user_ids.append(uid)
            cls.users[role_key] = {"id": uid, "username": uname, "password": pwd}

    @classmethod
    def tearDownClass(cls):
        # Clean up any leftover test products, branding changes, files, and ephemeral users
        if cls.temp_product_ids:
            with database._db_session() as conn:
                ph = ",".join("?" for _ in cls.temp_product_ids)
                conn.execute(f"DELETE FROM product_history WHERE product_id IN ({ph})", cls.temp_product_ids)
                conn.execute(f"DELETE FROM products WHERE id IN ({ph})", cls.temp_product_ids)
                conn.commit()
        with database._db_session() as conn:
            stale = conn.execute(
                "SELECT id FROM products WHERE model IN ('DFT-001','ARC-001','ACT-001','BW-8801','BW-8802','TAX-77','XLS-SAFE-1','TB-X1-900')"
            ).fetchall()
            if stale:
                sids = [r["id"] for r in stale]
                ph = ",".join("?" for _ in sids)
                conn.execute(f"DELETE FROM product_history WHERE product_id IN ({ph})", sids)
                conn.execute(f"DELETE FROM products WHERE id IN ({ph})", sids)
                conn.commit()
        database.update_catalog_branding(cls.orig_branding, actor="test_cleanup")
        for fpath in cls.temp_files:
            try:
                if fpath and os.path.isfile(fpath):
                    os.remove(fpath)
            except OSError:
                pass
        if cls.temp_user_ids:
            for uid in cls.temp_user_ids:
                cache_service.revoke_all_user_sessions(int(uid))
            with database._db_session() as conn:
                ph = ",".join("?" for _ in cls.temp_user_ids)
                conn.execute(f"DELETE FROM users WHERE id IN ({ph})", cls.temp_user_ids)
                conn.commit()

    def _new_client(self):
        client = app.test_client()
        client.environ_base["HTTP_USER_AGENT"] = self.UA
        return client

    def _get_csrf(self, client) -> str:
        resp = client.get("/", headers={"User-Agent": self.UA})
        self.assertEqual(resp.status_code, 200)
        token = _extract_csrf_from_html(resp.get_data(as_text=True))
        self.assertTrue(token)
        return token

    def _login_as(self, role_key: str):
        client = self._new_client()
        csrf = self._get_csrf(client)
        creds = self.users[role_key]
        resp = client.post(
            "/gw/auth/login",
            json={"identifier": creds["username"], "password": creds["password"]},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        data = resp.get_json()
        new_csrf = data.get("csrf_token") or self._get_csrf(client)
        return client, new_csrf

    def _create_temp_product(self, client, csrf, overrides=None) -> int:
        payload = {
            "product_name": "Test Telemetry Sensor X1",
            "brand": "TestBrand",
            "model": "TB-X1-900",
            "category": "Test Electronics",
            "price": "$125.00",
            "dimensions": "100 x 50 x 25 mm",
            "short_description": "Precision test sensor for automated catalog tests.",
            "description": "Detailed engineering sensor created strictly for test verification.",
            "features": ["Aluminum body", "USB-C telemetry"],
            "specifications": {"Weight": "180g"},
            "selling_points": ["Precision automated test sample"],
            "status": "active",
            "is_verified": False,
            "confidence_score": 0.91,
        }
        if overrides:
            payload.update(overrides)
        resp = client.post(
            "/gw/catalog/item",
            json=payload,
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        body = resp.get_json()
        pid = body.get("id") or body["product"]["id"]
        self.temp_product_ids.append(pid)
        return pid

    def _delete_temp_product(self, client, csrf, pid: int):
        resp = client.delete(
            f"/gw/catalog/item/{pid}",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertIn(resp.status_code, (200, 404))

    def test_01_readiness_headers_and_openapi_rbac(self):
        """Verify /readyz health check, response tracking headers, and /api/openapi.json RBAC."""
        anon = self._new_client()
        r = anon.get("/readyz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json().get("status"), "ready")
        self.assertTrue(r.headers.get("X-Request-ID"))
        self.assertIsNotNone(r.headers.get("X-Response-Time-Ms"))

        self.assertEqual(anon.get("/api/openapi.json").status_code, 401)

        buyer, _ = self._login_as("buyer")
        self.assertEqual(buyer.get("/api/openapi.json").status_code, 403)

        editor, _ = self._login_as("editor")
        spec_resp = editor.get("/api/openapi.json")
        self.assertEqual(spec_resp.status_code, 200)
        spec = spec_resp.get_json()
        self.assertEqual(spec.get("openapi"), "3.0.3")
        self.assertIn("/products", spec.get("paths", {}))
        self.assertIn("/gw/catalog/bulk", spec.get("paths", {}))

    def test_02_opencv_quality_and_ocr_pipeline(self):
        """Verify OpenCV image quality metrics, OCR preprocessing, signal regex, and mocked Cloud Vision."""
        png_bytes = _build_synthetic_label_png()
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(png_bytes)
            tmp_path = tf.name
        self.addCleanup(lambda: os.path.exists(tmp_path) and os.remove(tmp_path))

        quality = image_service.analyze_image_quality(tmp_path)
        self.assertTrue(quality["opencv_enabled"])
        self.assertGreater(quality["quality_score"], 0.0)
        self.assertIn("blur_score", quality)

        ocr_png, prep_quality = image_service.preprocess_image_for_ocr(tmp_path)
        self.assertIsNotNone(ocr_png)
        self.assertTrue(ocr_png.startswith(b"\x89PNG"))
        self.assertGreater(prep_quality["quality_score"], 0.0)

        signals = ocr_service.extract_structured_ocr_signals(
            "BrandX Model AB-4500\nMRP $249.50\nDimensions: 210 x 140 x 55 mm\nCapacity: 5000 mAh\nCE RoHS"
        )
        self.assertTrue(any("$249.50" in p for p in signals["prices"]), signals["prices"])
        self.assertIn("AB-4500", signals["models"])
        self.assertIn("210 x 140 x 55 mm", signals["dimensions"])
        self.assertIn("CE", signals["certifications"])
        self.assertIn("RoHS", signals["certifications"])

        fake_resp = MagicMock()
        fake_resp.ok = True
        fake_resp.json.return_value = {
            "responses": [
                {
                    "fullTextAnnotation": {"text": "BrandX AB-4500 $249.50\nCE"},
                    "logoAnnotations": [{"description": "BrandX"}],
                    "labelAnnotations": [{"description": "Electronics"}, {"description": "Audio"}],
                }
            ]
        }
        with patch.object(ocr_service, "_get_vision_auth", return_value=("https://vision.googleapis.com/v1/images:annotate?key=mock", {})), \
             patch.object(ocr_service.requests, "post", return_value=fake_resp):
            vis = ocr_service.extract_text_google_vision(ocr_png)

        self.assertEqual(vis.get("ocr_source"), "google_cloud_vision")
        self.assertTrue(any(l["brand"] == "BrandX" for l in vis.get("logos", [])))
        self.assertTrue(any(l["label"] == "Electronics" for l in vis.get("labels", [])))
        self.assertIn("AB-4500", vis["signals"]["models"])

        with patch.object(ocr_service, "is_google_vision_configured", return_value=False):
            pipe = ocr_service.run_ocr_pipeline(tmp_path)
        self.assertIn(pipe["ocr_source"], ("multimodal_vision", "local_opencv_metadata"))
        self.assertTrue(pipe["quality"]["opencv_enabled"])
        self.assertIn("signals", pipe)

    def test_03_gemini_anti_hallucination_and_retry_fallback(self):
        """Verify certification hallucination stripping, uncertain price downgrade, and 503 model fallback."""
        normalized = gemini_service._normalize_catalog_data(
            {
                "product_name": "Studio Microphone M1",
                "brand": "Unspecified Brand",
                "model": "M1",
                "price": "$99.00 (estimated)",
                "dimensions": "Not Available",
                "visible_label_text": "Studio Microphone M1",
                "features": ["CE certified", "ISO 9001 approved", "Cardioid condenser capsule"],
                "specifications": {"Certification": "FCC", "Pickup": "Cardioid"},
                "verified_fields": ["product_name", "price", "brand"],
                "suggested_fields": [],
                "field_confidence": {"price": 0.95, "product_name": 0.92},
                "overall_confidence": 0.9,
            },
            image_path="studio_mic.jpg",
            source="gemini_vision",
            ocr_result={"ocr_text": "Studio Microphone M1"},
        )
        self.assertNotIn("CE certified", normalized["features"])
        self.assertNotIn("ISO 9001 approved", normalized["features"])
        self.assertIn("Cardioid condenser capsule", normalized["features"])
        self.assertIn("(unverified)", normalized["specifications"]["Certification"])
        self.assertIn("price", normalized["suggested_fields"])
        self.assertNotIn("price", normalized["verified_fields"])
        self.assertNotIn("brand", normalized["verified_fields"])
        self.assertTrue(normalized["needs_verification"])
        self.assertIn("warning", normalized)

        # Mock Gemini client where first model raises 503 and second succeeds
        png_bytes = _build_synthetic_label_png()
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(png_bytes)
            tmp_path = tf.name
        self.addCleanup(lambda: os.path.exists(tmp_path) and os.remove(tmp_path))

        good_payload = {
            "product_name": "Sonic Mixer S2",
            "brand": "SonicBrand",
            "model": "S2-PRO",
            "category": "Pro Audio",
            "price": "$199.00",
            "dimensions": "200 x 120 x 45 mm",
            "short_description": "Compact audio mixer for studio routing.",
            "description": "Full studio audio mixer description.",
            "features": ["4-channel XLR input", "Low-noise preamp"],
            "specifications": [{"key": "Inputs", "value": "4 XLR"}],
            "selling_points": ["Studio clarity"],
            "tags": ["audio", "mixer"],
            "seo_title": "Sonic Mixer S2 - SonicBrand",
            "seo_description": "Compact audio mixer for studio routing.",
            "visible_label_text": "SonicBrand S2-PRO $199.00",
            "verified_fields": ["product_name", "brand", "price"],
            "suggested_fields": [],
            "field_confidence": [{"field": "product_name", "score": 0.96}],
            "overall_confidence": 0.94,
        }

        calls = {"n": 0}

        def _fake_generate_content(**kwargs):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise RuntimeError("503 Service Unavailable high demand")
            return SimpleNamespace(text=json.dumps(good_payload))

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_fake_generate_content))
        with patch.object(gemini_service, "get_genai_client", return_value=fake_client), \
             patch.object(ocr_service, "is_google_vision_configured", return_value=False), \
             patch("services.gemini_service.time.sleep", return_value=None):
            res = gemini_service.analyze_product_image(tmp_path, model_name=Config.GEMINI_DEFAULT_MODEL, api_key="dummy-key-1234567890")

        self.assertEqual(calls["n"], 3)
        self.assertTrue(res["extraction_source"].startswith("gemini:"), res["extraction_source"])
        self.assertEqual(res["product_name"], "Sonic Mixer S2")

    def test_04_pagination_numeric_sort_and_status_visibility(self):
        """Verify draft/archived hiding from public, pagination metadata, and numeric price sorting."""
        editor, csrf = self._login_as("editor")
        anon = self._new_client()

        draft_id = self._create_temp_product(editor, csrf, {
            "product_name": "Hidden Draft Item",
            "model": "DFT-001",
            "price": "$15.25",
            "status": "draft",
        })
        arch_id = self._create_temp_product(editor, csrf, {
            "product_name": "Hidden Archived Item",
            "model": "ARC-001",
            "price": "$9876.00",
            "status": "archived",
        })
        cheap_id = self._create_temp_product(editor, csrf, {
            "product_name": "Active Affordable Item",
            "model": "ACT-001",
            "price": "$9.99",
            "status": "active",
        })
        self.addCleanup(lambda: [self._delete_temp_product(editor, csrf, pid) for pid in (draft_id, arch_id, cheap_id)])

        # Public listing excludes draft/archived
        pub_resp = anon.get("/products")
        self.assertEqual(pub_resp.status_code, 200)
        pub_ids = {p["id"] for p in pub_resp.get_json()}
        self.assertNotIn(draft_id, pub_ids)
        self.assertNotIn(arch_id, pub_ids)
        self.assertIn(cheap_id, pub_ids)

        # Public direct fetch of draft must 404
        self.assertEqual(anon.get(f"/gw/catalog/item/{draft_id}").status_code, 404)

        # Editor sees draft when explicitly filtered
        staff_drafts = editor.get("/gw/catalog?status=draft").get_json()
        self.assertIn(draft_id, {p["id"] for p in staff_drafts})

        # Paginated query + numeric ascending sort puts $9.99 first
        paged_resp = anon.get("/gw/catalog?paginated=1&page=1&per_page=3&sort=price_asc")
        self.assertEqual(paged_resp.status_code, 200)
        paged = paged_resp.get_json()
        self.assertEqual(paged["page"], 1)
        self.assertEqual(paged["per_page"], 3)
        self.assertEqual(len(paged["items"]), 3)
        self.assertEqual(paged["items"][0]["id"], cheap_id)

        # Invalid pagination parameters return 400; out-of-range per_page safely clamps to 100
        self.assertEqual(anon.get("/gw/catalog?paginated=1&page=abc").status_code, 400)
        self.assertEqual(anon.get("/gw/catalog?paginated=1&per_page=abc").status_code, 400)
        clamped = anon.get("/gw/catalog?paginated=1&per_page=999")
        self.assertEqual(clamped.status_code, 200)
        self.assertLessEqual(clamped.get_json()["per_page"], 100)

    def test_05_duplicates_history_and_bulk_operations(self):
        """Verify audit history trail, duplicate detection, and bulk verify/status/category/delete."""
        editor, csrf = self._login_as("editor")
        p1 = self._create_temp_product(editor, csrf, {"product_name": "Bulk Widget A", "model": "BW-8801", "status": "draft"})
        p2 = self._create_temp_product(editor, csrf, {"product_name": "Bulk Widget B", "model": "BW-8802", "status": "draft"})
        self.addCleanup(lambda: [self._delete_temp_product(editor, csrf, pid) for pid in (p1, p2)])

        hist_resp = editor.get(f"/gw/catalog/item/{p1}/history")
        self.assertEqual(hist_resp.status_code, 200)
        hist = hist_resp.get_json()
        self.assertTrue(any(h["action"] == "created" for h in hist), hist)

        dup_resp = editor.post(
            "/gw/catalog/duplicates",
            json={"product_name": "Bulk Widget A", "brand": "TestBrand", "model": "BW-8801"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(dup_resp.status_code, 200)
        dups = dup_resp.get_json()["duplicates"]
        self.assertTrue(any(d["id"] == p1 for d in dups))

        for action, val in (("verify", None), ("set_status", "active"), ("set_category", "Bulk Category")):
            b_resp = editor.post(
                "/gw/catalog/bulk",
                json={"product_ids": [p1, p2], "action": action, "value": val},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
            )
            self.assertEqual(b_resp.status_code, 200)
            self.assertTrue(b_resp.get_json()["success"])

        item1 = editor.get(f"/gw/catalog/item/{p1}").get_json()
        self.assertEqual(item1["status"], "active")
        self.assertTrue(item1["is_verified"])
        self.assertEqual(item1["category"], "Bulk Category")

        del_resp = editor.post(
            "/gw/catalog/bulk",
            json={"product_ids": [p1, p2], "action": "delete"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.get_json()["updated"], 2)
        self.assertEqual(editor.get(f"/gw/catalog/item/{p1}").status_code, 404)

    def test_06_taxonomy_management_and_rename(self):
        """Verify /gw/taxonomy aggregation and batch category/brand renaming."""
        editor, csrf = self._login_as("editor")
        pid = self._create_temp_product(editor, csrf, {
            "product_name": "Taxonomy Test Unit",
            "model": "TAX-77",
            "category": "Legacy Test Cat",
            "brand": "Legacy Test Brand",
        })
        self.addCleanup(lambda: self._delete_temp_product(editor, csrf, pid))

        tax = editor.get("/gw/taxonomy").get_json()
        self.assertTrue(any(c["name"] == "Legacy Test Cat" for c in tax["categories"]))

        r1 = editor.post(
            "/gw/taxonomy/rename",
            json={"kind": "category", "old_name": "Legacy Test Cat", "new_name": "Renamed Test Cat"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(r1.status_code, 200)
        r2 = editor.post(
            "/gw/taxonomy/rename",
            json={"kind": "brand", "old_name": "Legacy Test Brand", "new_name": "Renamed Test Brand"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(r2.status_code, 200)

        updated = editor.get(f"/gw/catalog/item/{pid}").get_json()
        self.assertEqual(updated["category"], "Renamed Test Cat")
        self.assertEqual(updated["brand"], "Renamed Test Brand")

    def test_07_branding_logo_pdf_templates_and_excel_export(self):
        """Verify company branding/logo upload, multi-template PDFs, and formula-safe Excel .xlsx export."""
        editor, csrf = self._login_as("editor")
        anon = self._new_client()
        self.addCleanup(lambda: database.update_catalog_branding(self.orig_branding, actor="test_restore"))

        b_resp = editor.post(
            "/gw/branding",
            json={
                "company_name": "Acme Hardware Lab",
                "company_tagline": "Verified Engineering Catalog",
                "brand_color": "#0f766e",
                "secondary_color": "#0284c7",
                "default_pdf_template": "technical",
            },
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(b_resp.status_code, 200)
        self.assertEqual(anon.get("/gw/branding").get_json()["company_name"], "Acme Hardware Lab")

        logo_bytes = _build_synthetic_label_png(["ACME"], size=(240, 120))
        logo_resp = editor.post(
            "/gw/branding/logo",
            data={"logo": (io.BytesIO(logo_bytes), "acme_logo.png")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(logo_resp.status_code, 200, logo_resp.get_data(as_text=True))
        logo_rel = logo_resp.get_json()["logo_path"].lstrip("/")
        logo_abs = os.path.join(Config.BASE_DIR, logo_rel)
        self.temp_files.append(logo_abs)
        self.assertTrue(os.path.isfile(logo_abs))

        for tmpl, paper in (("executive", "letter"), ("technical", "a4"), ("compact", "letter")):
            pdf_r = anon.get(f"/export/pdf?template={tmpl}&paper={paper}&group_by_category=true")
            self.assertEqual(pdf_r.status_code, 200)
            self.assertEqual(pdf_r.mimetype, "application/pdf")
            self.assertTrue(pdf_r.data.startswith(b"%PDF-"))

        single_pdf = anon.get("/export/pdf/3?template=technical&paper=a4")
        self.assertEqual(single_pdf.status_code, 200)
        self.assertTrue(single_pdf.data.startswith(b"%PDF-"))

        # Excel export + formula injection protection
        formula_pid = self._create_temp_product(editor, csrf, {
            "product_name": '=HYPERLINK("http://evil.example","Click")',
            "model": "XLS-SAFE-1",
            "status": "active",
        })
        self.addCleanup(lambda: self._delete_temp_product(editor, csrf, formula_pid))

        xlsx_r = anon.get("/export/xlsx")
        self.assertEqual(xlsx_r.status_code, 200)
        self.assertIn("spreadsheetml.sheet", xlsx_r.mimetype)
        self.assertTrue(xlsx_r.data.startswith(b"PK\x03\x04"))

        wb = openpyxl.load_workbook(io.BytesIO(xlsx_r.data))
        self.assertIn("Catalog Products", wb.sheetnames)
        self.assertIn("Catalog Summary", wb.sheetnames)
        sheet_vals = [str(cell.value or "") for row in wb["Catalog Products"].iter_rows() for cell in row]
        self.assertTrue(any(v.startswith("'=HYPERLINK") for v in sheet_vals))

    def test_08_admin_user_governance_activity_and_413_handler(self):
        """Verify admin user management, self-demotion guard, audit activity feed, and 413 payload error."""
        admin, a_csrf = self._login_as("admin")
        anon = self._new_client()

        self.assertEqual(anon.get("/gw/admin/users").status_code, 401)
        self.assertEqual(anon.get("/gw/admin/activity").status_code, 401)

        users_resp = admin.get("/gw/admin/users")
        self.assertEqual(users_resp.status_code, 200)
        users_list = users_resp.get_json()
        self.assertTrue(all("password_hash" not in u for u in users_list))

        # Cannot demote self
        self_demote = admin.put(
            f"/gw/admin/users/{self.users['admin']['id']}",
            json={"role": "viewer"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": a_csrf, "User-Agent": self.UA},
        )
        self.assertEqual(self_demote.status_code, 400)

        # Toggle ephemeral buyer role -> editor -> viewer
        buyer_id = self.users["buyer"]["id"]
        promo = admin.put(
            f"/gw/admin/users/{buyer_id}",
            json={"role": "editor", "is_active": True},
            headers={"Origin": "http://localhost", "X-CSRF-Token": a_csrf, "User-Agent": self.UA},
        )
        self.assertEqual(promo.status_code, 200)
        revert = admin.put(
            f"/gw/admin/users/{buyer_id}",
            json={"role": "viewer", "is_active": True},
            headers={"Origin": "http://localhost", "X-CSRF-Token": a_csrf, "User-Agent": self.UA},
        )
        self.assertEqual(revert.status_code, 200)

        act_resp = admin.get("/gw/admin/activity")
        self.assertEqual(act_resp.status_code, 200)
        self.assertIsInstance(act_resp.get_json(), list)

        # Oversized request check (413)
        editor, e_csrf = self._login_as("editor")
        huge_payload = b"x" * (Config.MAX_CONTENT_LENGTH + 1024)
        oversized = editor.post(
            "/gw/catalog/item",
            data=huge_payload,
            content_type="application/json",
            headers={"Origin": "http://localhost", "X-CSRF-Token": e_csrf, "User-Agent": self.UA},
        )
        self.assertEqual(oversized.status_code, 413)
        self.assertIn("exceeds", (oversized.get_json().get("message") or "").lower())

    def test_09_ai_error_classification_grounding_and_unicode_pdf(self):
        """Verify 429 vs 401/403 detection, text-brief anti-hallucination guard, barcode OCR signals, and INR PDF export."""
        from services import pdf_service

        # 429 payload containing digits 401/403 inside resource id must NOT be treated as auth error
        quota_msg = "429 RESOURCE_EXHAUSTED: quota exceeded for project 40199403 while calling generateContent"
        self.assertFalse(gemini_service._is_auth_ai_error(quota_msg, SimpleNamespace(code=429)))
        self.assertFalse(gemini_service._is_auth_ai_error(quota_msg))
        self.assertTrue(gemini_service._is_auth_ai_error("401 UNAUTHENTICATED: API_KEY_INVALID"))

        # Grounding guard strips unprinted certs/IP ratings on text-brief mode too
        grounded = gemini_service._normalize_catalog_data(
            {
                "product_name": "Studio Condenser Mic M-1",
                "brand": "AudioLab",
                "features": ["Cardioid pattern", "IP68 waterproof", "CE certified"],
                "selling_points": ["Broadcast vocal clarity", "FCC certified studio design"],
                "specifications": {"Connector": "XLR", "Rating": "UL Listed"},
            },
            image_path="",
            source="gemini_prompt",
            input_brief="Cardioid XLR condenser microphone by AudioLab for vocals.",
        )
        feat_joined = " ".join(grounded["features"]).upper()
        usp_joined = " ".join(grounded["selling_points"]).upper()
        self.assertNotIn("IP68", feat_joined)
        self.assertNotIn("CE CERTIFIED", feat_joined)
        self.assertNotIn("FCC", usp_joined)
        self.assertIn("(unverified)", grounded["specifications"]["Rating"].lower())

        # Barcode OCR signal extraction & OpenCV preprocessing
        signals = ocr_service.extract_structured_ocr_signals(
            "Model: PRO-450 EAN 8901234567890 MRP ₹2,499 IP68 waterproof"
        )
        self.assertIn("8901234567890", signals["barcodes"])
        self.assertIn("IP68", signals["certifications"])

        small_png = _build_synthetic_label_png(["PRO-450"], size=(240, 160))
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(small_png)
            tmp_img_path = tf.name
        self.temp_files.append(tmp_img_path)

        enh_bytes, q = image_service.preprocess_image_for_ocr(tmp_img_path)
        self.assertTrue(len(enh_bytes) > 100)
        self.assertTrue(q.get("ocr_upscaled"))
        barcodes_found = image_service.detect_barcodes_and_qr(tmp_img_path)
        self.assertIsInstance(barcodes_found, list)

        # Unicode Rupee & checkmark rendering across Letter/A4 templates
        sample_prod = {
            "id": 999,
            "product_name": "INR Probe ✓ Series",
            "brand": "Acme",
            "category": "Instruments",
            "model": "INR-1",
            "price": "₹2,499",
            "dimensions": "100 x 50 mm",
            "status": "active",
            "is_verified": True,
            "short_description": "Precision probe priced in ₹ INR.",
            "description": "Includes ✓ calibrated certificate.",
            "features": ["Calibrated in India (₹)", "✓ Stainless enclosure"],
            "specifications": {"Power": "5V DC", "Price": "₹2,499"},
            "selling_points": ["✓ Ready stock"],
        }
        pdf_out = pdf_service.generate_catalog_pdf(
            [sample_prod], base_dir=PROJECT_ROOT, template="technical", paper_size="a4"
        )
        self.assertTrue(pdf_out.startswith(b"%PDF-"))

    def test_10_summary_malformed_json_upload_asset_bulk_unverify_and_history_diffs(self):
        """Verify /gw/catalog/summary, 400 on bad JSON, /gw/studio/upload-asset, bulk unverify/set_brand, and rich history diffs."""
        anon = self._new_client()
        editor, csrf = self._login_as("editor")

        # Lightweight summary endpoint omits large fields
        sum_resp = anon.get("/gw/catalog/summary")
        self.assertEqual(sum_resp.status_code, 200)
        summary_items = sum_resp.get_json()
        self.assertIsInstance(summary_items, list)
        if summary_items:
            self.assertIn("product_name", summary_items[0])
            self.assertNotIn("ocr_text", summary_items[0])

        # Malformed JSON must cleanly return 400 rather than 500
        bad_json = editor.post(
            "/gw/catalog/item",
            data="{malformed-json",
            content_type="application/json",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(bad_json.status_code, 400)

        # Upload asset without overwriting AI fields
        img_bytes = _build_synthetic_label_png(["ASSET-UP-99"])
        up1 = editor.post(
            "/gw/studio/upload-asset",
            data={"image": (io.BytesIO(img_bytes), "asset_test.png")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(up1.status_code, 200, up1.get_data(as_text=True))
        up1_data = up1.get_json()
        img_rel = up1_data["image_path"]
        img_hash = up1_data["image_metadata"]["image_hash"]
        self.temp_files.append(os.path.join(Config.BASE_DIR, img_rel.lstrip("/")))
        webp_path = os.path.splitext(os.path.join(Config.BASE_DIR, img_rel.lstrip("/")))[0] + ".webp"
        self.temp_files.append(webp_path)

        pid = self._create_temp_product(editor, csrf, {
            "product_name": "Manual Asset Product",
            "brand": "OldBrand",
            "model": "ASSET-99",
            "category": "Sensors",
            "price": "₹1,200",
            "status": "draft",
            "is_verified": True,
            "image_path": img_rel,
            "image_hash": img_hash,
        })
        self.addCleanup(lambda: self._delete_temp_product(editor, csrf, pid))

        # Duplicate image detection on upload-asset
        up2 = editor.post(
            "/gw/studio/upload-asset",
            data={"image": (io.BytesIO(img_bytes), "asset_dup.png")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(up2.status_code, 200)
        up2_data = up2.get_json()
        dup_rel = up2_data["image_path"]
        self.temp_files.append(os.path.join(Config.BASE_DIR, dup_rel.lstrip("/")))
        self.temp_files.append(os.path.splitext(os.path.join(Config.BASE_DIR, dup_rel.lstrip("/")))[0] + ".webp")
        self.assertTrue(any(d["id"] == pid for d in up2_data.get("duplicate_matches", [])))

        # Rich update records field diffs across selling_points / features / specs
        upd = editor.put(
            f"/gw/catalog/item/{pid}",
            json={
                "short_description": "Updated compact sensor summary",
                "selling_points": ["Fast response", "DIN-rail mountable"],
                "specifications": {"Voltage": "24V DC"},
            },
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(upd.status_code, 200)

        hist_resp = editor.get(f"/gw/catalog/item/{pid}/history")
        self.assertEqual(hist_resp.status_code, 200)
        hist = hist_resp.get_json()
        self.assertTrue(any("selling_points" in (h.get("changes") or {}) for h in hist))

        # Bulk set_brand + unverify
        b_brand = editor.post(
            "/gw/catalog/bulk",
            json={"product_ids": [pid], "action": "set_brand", "value": "NewBrandCo"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(b_brand.status_code, 200)
        b_unv = editor.post(
            "/gw/catalog/bulk",
            json={"product_ids": [pid], "action": "unverify"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
        )
        self.assertEqual(b_unv.status_code, 200)

        item_after = editor.get(f"/gw/catalog/item/{pid}").get_json()
        self.assertEqual(item_after["brand"], "NewBrandCo")
        self.assertFalse(item_after["is_verified"])

    def test_11_batch_image_queue_and_worker_execution(self):
        """Verify /gw/studio/batch queueing, worker catalog.analyze_image processing, and /gw/jobs/<id> polling."""
        from services import worker_service

        anon = self._new_client()
        anon_csrf = self._get_csrf(anon)
        editor, csrf = self._login_as("editor")

        self.assertEqual(anon.post("/gw/studio/batch").status_code, 403)
        self.assertEqual(
            anon.post(
                "/gw/studio/batch",
                headers={"Origin": "http://localhost", "X-CSRF-Token": anon_csrf, "User-Agent": self.UA},
            ).status_code,
            401,
        )
        self.assertEqual(
            editor.post(
                "/gw/studio/batch",
                data={},
                content_type="multipart/form-data",
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
            ).status_code,
            400,
        )

        fake_draft = {
            "product_name": "Batch Extracted Gauge",
            "brand": "BatchBrand",
            "model": "BG-100",
            "category": "Meters",
            "price": "$49.00",
            "dimensions": "100 x 50 mm",
            "short_description": "Batch test item",
            "description": "Batch processed catalog unit.",
            "features": ["Compact body"],
            "specifications": {"Voltage": "12V"},
            "selling_points": ["Fast readout"],
            "tags": ["batch"],
            "seo_title": "Batch Extracted Gauge",
            "seo_description": "Batch test item",
            "confidence_score": 0.9,
            "field_confidence": {"product_name": 0.9},
            "verified_fields": ["product_name"],
            "suggested_fields": [],
            "needs_verification": False,
            "extraction_source": "gemini",
            "ocr_text": "",
            "ocr_source": "multimodal_vision",
            "image_quality": {},
        }

        img1 = _build_synthetic_label_png(["BATCH-A1", "$49.00"])
        img2 = _build_synthetic_label_png(["BATCH-B2", "$79.00"])
        with patch.object(gemini_service, "analyze_product_image", side_effect=lambda *a, **kw: dict(fake_draft)):
            batch_resp = editor.post(
                "/gw/studio/batch",
                data={
                    "images": [(io.BytesIO(img1), "batch1.png"), (io.BytesIO(img2), "batch2.png")],
                    "model": "gemini-4-hydrogen",
                    "save_immediately": "true",
                },
                content_type="multipart/form-data",
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf, "User-Agent": self.UA},
            )
            self.assertEqual(batch_resp.status_code, 202, batch_resp.get_data(as_text=True))
            batch_data = batch_resp.get_json()
            self.assertEqual(len(batch_data["jobs"]), 2)
            for j in batch_data["jobs"]:
                rel = j["image_path"].lstrip("/")
                self.temp_files.append(os.path.join(Config.BASE_DIR, rel))
                self.temp_files.append(os.path.splitext(os.path.join(Config.BASE_DIR, rel))[0] + ".webp")

            worker_service.process_pending_once(max_jobs=10)

            import time as _t
            for j in batch_data["jobs"]:
                st_data = {}
                for _ in range(30):
                    st = editor.get(f"/gw/jobs/{j['job_id']}")
                    self.assertEqual(st.status_code, 200)
                    st_data = st.get_json()
                    if st_data.get("status") in ("completed", "failed"):
                        break
                    _t.sleep(0.1)
                pid = (st_data.get("result") or {}).get("product_id")
                if pid:
                    self.temp_product_ids.append(pid)
                    self.addCleanup(lambda p=pid: self._delete_temp_product(editor, csrf, p))
                self.assertEqual(st_data.get("status"), "completed", st_data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
