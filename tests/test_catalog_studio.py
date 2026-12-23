import io
import json
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
from PIL import Image, ImageDraw

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app
from config import Config
import database
from services import (
    cache_service,
    catalog_generation_service,
    gemini_service,
    product_identification_service,
    product_matching_service,
    product_search_service,
    source_verification_service,
)


def _extract_csrf(html_text: str) -> str:
    m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html_text)
    return m.group(1) if m else ""


def _make_png(lines=None, size=(480, 320)) -> bytes:
    img = Image.new("RGB", size, (250, 250, 250))
    draw = ImageDraw.Draw(img)
    y = 40
    for txt in (lines or ["STUDIO HEADPHONES", "MATTE BLACK"]):
        draw.text((40, y), txt, fill=(23, 23, 23))
        y += 40
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class CatalogStudioE2ETests(unittest.TestCase):
    UA = "CatalogStudioTest/3.0"

    @classmethod
    def setUpClass(cls):
        database.init_db()
        cls.orig_settings = database.get_system_settings()
        cls.temp_user_ids = []
        cls.temp_product_ids = []
        cls.temp_files = []

        cls.admin_creds = {"username": "e2e_admin_30", "email": "e2e_admin_30@example.org", "password": "StrongAdmin!30"}
        cls.user_a_creds = {"username": "e2e_usera_30", "email": "e2e_usera_30@example.org", "password": "StrongUserA!30"}
        cls.user_b_creds = {"username": "e2e_userb_30", "email": "e2e_userb_30@example.org", "password": "StrongUserB!30"}

        for creds, role in ((cls.admin_creds, "admin"), (cls.user_a_creds, "user"), (cls.user_b_creds, "user")):
            with database._db_session() as conn:
                row = conn.execute("SELECT id FROM users WHERE username = ? OR email = ?", (creds["username"], creds["email"])).fetchone()
                if row:
                    cache_service.revoke_all_user_sessions(int(row["id"]))
                    conn.execute("DELETE FROM generation_logs WHERE user_id = ?", (row["id"],))
                    conn.execute("DELETE FROM products WHERE user_id = ?", (row["id"],))
                    conn.execute("DELETE FROM users WHERE id = ?", (row["id"],))
                    conn.commit()
            res = database.create_user(creds["username"], creds["email"], creds["password"], role=role)
            assert res["success"], res
            cls.temp_user_ids.append(res["user"]["id"])

        with database._db_session() as conn:
            r_extra = conn.execute("SELECT id FROM users WHERE username = 'reg_test_30'").fetchone()
            if r_extra:
                conn.execute("DELETE FROM users WHERE id = ?", (r_extra["id"],))
                conn.commit()

    @classmethod
    def tearDownClass(cls):
        if cls.temp_product_ids:
            with database._db_session() as conn:
                ph = ",".join("?" for _ in cls.temp_product_ids)
                conn.execute(f"DELETE FROM products WHERE id IN ({ph})", cls.temp_product_ids)
                conn.commit()
        if cls.temp_user_ids:
            for uid in cls.temp_user_ids:
                cache_service.revoke_all_user_sessions(int(uid))
            with database._db_session() as conn:
                ph = ",".join("?" for _ in cls.temp_user_ids)
                conn.execute(f"DELETE FROM generation_logs WHERE user_id IN ({ph})", cls.temp_user_ids)
                conn.execute(f"DELETE FROM products WHERE user_id IN ({ph})", cls.temp_user_ids)
                conn.execute(f"DELETE FROM users WHERE id IN ({ph})", cls.temp_user_ids)
                conn.commit()
        database.update_system_settings(cls.orig_settings, actor="test_cleanup")
        for fp in cls.temp_files:
            try:
                if fp and os.path.isfile(fp):
                    os.remove(fp)
            except OSError:
                pass

    def _client(self):
        c = app.test_client()
        c.environ_base["HTTP_USER_AGENT"] = self.UA
        return c

    def _login(self, creds):
        c = self._client()
        r = c.get("/login")
        self.assertEqual(r.status_code, 200)
        csrf = _extract_csrf(r.get_data(as_text=True))
        resp = c.post(
            "/api/auth/login",
            json={"identifier": creds["username"], "password": creds["password"]},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return c, resp.get_json()["csrf_token"]

    def test_01_auth_lifecycle_and_role_isolation(self):
        """Test Register (never admin), Forgot/Reset Password, Login, Logout, and protected routes."""
        anon = self._client()
        self.assertEqual(anon.get("/").status_code, 302)
        self.assertEqual(anon.get("/catalog").status_code, 302)
        self.assertEqual(anon.get("/admin").status_code, 302)
        self.assertEqual(anon.get("/api/products").status_code, 401)
        self.assertEqual(anon.get("/api/admin/overview").status_code, 401)
        self.assertEqual(anon.get("/static/js/admin.js").status_code, 403)

        # Register new user attempting to pass role='admin' must remain 'user'
        reg_page = anon.get("/register")
        self.assertEqual(reg_page.status_code, 200)
        csrf = _extract_csrf(reg_page.get_data(as_text=True))
        reg_resp = anon.post(
            "/api/auth/register",
            json={
                "username": "reg_test_30",
                "email": "reg_test_30@example.org",
                "password": "RegPass30!Strong",
                "role": "admin",
            },
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(reg_resp.status_code, 201, reg_resp.get_data(as_text=True))
        reg_data = reg_resp.get_json()
        self.assertEqual(reg_data["user"]["role"], "user")
        self.temp_user_ids.append(reg_data["user"]["id"])

        # Non-admin blocked from admin endpoints & admin.js
        self.assertEqual(anon.get("/api/admin/overview").status_code, 403)
        self.assertEqual(anon.get("/static/js/admin.js").status_code, 403)
        self.assertEqual(anon.get("/admin").status_code, 302)

        # Logout
        lo = anon.post("/api/auth/logout", headers={"Origin": "http://localhost", "X-CSRF-Token": reg_data["csrf_token"]})
        self.assertEqual(lo.status_code, 200)
        self.assertEqual(anon.get("/api/products").status_code, 401)

        # Forgot + Reset password
        fg_page = anon.get("/forgot-password")
        fg_csrf = _extract_csrf(fg_page.get_data(as_text=True))
        fg_resp = anon.post(
            "/api/auth/forgot-password",
            json={"email": "reg_test_30@example.org"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": fg_csrf},
        )
        self.assertEqual(fg_resp.status_code, 200)
        reset_url = fg_resp.get_json().get("reset_url", "")
        self.assertIn("token=", reset_url)
        token = reset_url.split("token=")[-1]

        rp_resp = anon.post(
            "/api/auth/reset-password",
            json={"email": "reg_test_30@example.org", "token": token, "new_password": "NewPass30!Strong"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": fg_csrf},
        )
        self.assertEqual(rp_resp.status_code, 200)

    def test_02_image_upload_validation_and_ai_generation_flows(self):
        """Test valid/invalid/corrupted uploads, AI generation, anti-hallucination, section regen, dedup, and failure logs."""
        client, csrf = self._login(self.user_a_creds)

        # Invalid extension
        bad_ext = client.post(
            "/api/ai/upload-image",
            data={"image": (io.BytesIO(b"not-an-image"), "bad.txt")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(bad_ext.status_code, 400)

        # Corrupted PNG bytes
        corrupt = client.post(
            "/api/ai/upload-image",
            data={"image": (io.BytesIO(b"\x89PNG\r\n\x1a\ncorrupt"), "corrupt.png")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(corrupt.status_code, 400)

        # Valid upload
        png_bytes = _make_png()
        up = client.post(
            "/api/ai/upload-image",
            data={"image": (io.BytesIO(png_bytes), "headphones.png")},
            content_type="multipart/form-data",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(up.status_code, 200, up.get_data(as_text=True))
        img_url = up.get_json()["image_path"]
        rel = img_url.lstrip("/")
        self.temp_files.append(os.path.join(Config.BASE_DIR, rel))
        self.temp_files.append(os.path.splitext(os.path.join(Config.BASE_DIR, rel))[0] + ".webp")

        fake_ai_json = json.dumps({
            "product_name": "Studio Wireless Headphones",
            "product_title": "Matte Black Studio Wireless Headphones",
            "category": "Electronics",
            "subcategory": "Audio",
            "brand": "Unspecified",
            "product_type": "Over-Ear Headphones",
            "model": None,
            "price": "Not Available",
            "dimensions": "Not Available",
            "short_description": "Matte black over-ear wireless headphones.",
            "description": "Minimalist matte black over-ear headphones designed for everyday listening.",
            "features": ["Over-ear cushioned earcups", "IP68 waterproof", "CE certified"],
            "selling_points": ["Clean matte finish"],
            "benefits": ["Comfortable extended wear"],
            "use_cases": ["Commuting", "Desk work"],
            "color": "Black",
            "material": "",
            "pattern": "Solid",
            "style": "Minimalist",
            "shape": "Over-ear",
            "finish": "Matte",
            "specifications": [{"key": "Device Type", "value": "Headphones"}],
            "seo_title": "Matte Black Studio Wireless Headphones",
            "seo_description": "Minimalist matte black over-ear headphones.",
            "search_keywords": ["wireless headphones", "matte black headphones"],
            "tags": ["headphones", "audio"],
            "image_alt_text": "Matte black over-ear headphones",
            "url_slug": "matte-black-studio-headphones",
            "visible_label_text": "STUDIO HEADPHONES",
            "verified_fields": ["product_name", "color"],
            "suggested_fields": ["category", "short_description"],
            "field_confidence": [{"field": "product_name", "score": 0.9}],
            "overall_confidence": 0.86,
        })
        fake_resp = SimpleNamespace(
            text=fake_ai_json,
            usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=180, total_token_count=300),
        )
        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: fake_resp))

        with patch.object(gemini_service, "get_genai_client", return_value=fake_client), \
             patch.object(catalog_generation_service, "run_identification_phase", return_value={
                 "ocr_result": {"ocr_text": "STUDIO HEADPHONES", "signals": {}},
                 "identification": {"brand_name": "StudioAudio", "product_name": "Studio Wireless Headphones", "model_number": "SWH-1", "is_unbranded_or_custom": False, "ocr_text": "STUDIO HEADPHONES"},
                 "search_payload": {"results": [{"title": "Official StudioAudio SWH-1", "url": "https://studioaudio.example/swh-1", "domain": "studioaudio.example", "source_label": "Official Brand Information"}], "grounded_summary": "StudioAudio SWH-1"},
                 "matching": {"match_confidence": "HIGH", "needs_candidate_selection": False, "candidates": [{"brand": "StudioAudio", "product_name": "Studio Wireless Headphones", "model_number": "SWH-1", "variant": "Black", "price": "₹4,999", "source_website": "studioaudio.example", "source_url": "https://studioaudio.example/swh-1", "match_confidence": "HIGH"}]},
             }), \
             patch.object(catalog_generation_service, "run_research_phase", return_value={
                 "success": True,
                 "mode": "verified_research",
                 "duration_ms": 120,
                 "ai_model": "gemini-4-hydrogen",
                 "token_usage": {"prompt_tokens": 120, "output_tokens": 180, "total_tokens": 300},
                 "product": {
                     **json.loads(fake_ai_json),
                     "features": ["Over-ear cushioned earcups"],
                     "brand_claimed_features": ["40mm Neodymium Drivers", "30-hour playback"],
                     "mrp": "₹6,999",
                     "selling_price": "₹4,999",
                     "lowest_verified_price": "₹4,999",
                     "price_comparison": [{"retailer": "Official Store", "mrp": "₹6,999", "selling_price": "₹4,999", "discount": "29%", "availability": "In Stock", "product_link": "https://studioaudio.example/swh-1", "last_checked": "2026-12-23"}],
                     "sources_references": [{"title": "Official StudioAudio SWH-1", "url": "https://studioaudio.example/swh-1", "source_type": "Official Brand Information"}],
                     "match_confidence": "HIGH",
                     "image_path": img_url,
                 },
             }):
            gen1 = client.post(
                "/api/ai/generate",
                json={"image_path": img_url, "instructions": "Emphasize comfort"},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            )
            self.assertEqual(gen1.status_code, 200, gen1.get_data(as_text=True))
            g1_data = gen1.get_json()
            self.assertTrue(g1_data["success"])
            prod = g1_data["product"]
            self.assertEqual(prod["match_confidence"], "HIGH")
            self.assertEqual(prod["selling_price"], "₹4,999")
            self.assertEqual(prod["brand_claimed_features"][0], "40mm Neodymium Drivers")

            # Duplicate rapid request returns cached response without re-billing
            gen_dup = client.post(
                "/api/ai/generate",
                json={"image_path": img_url, "instructions": "Emphasize comfort"},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            )
            self.assertEqual(gen_dup.status_code, 200)
            self.assertTrue(gen_dup.get_json().get("cached"))

            # Targeted section regeneration
            sec_resp = client.post(
                "/api/ai/regenerate-section",
                json={"section": "seo", "product": prod, "image_path": img_url},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            )
            self.assertEqual(sec_resp.status_code, 200)
            self.assertEqual(sec_resp.get_json()["section"], "seo")

        # Source verification strips fabricated URLs not in grounded search results
        sv = source_verification_service.validate_and_label_sources(
            {"sources_references": [{"title": "Fake", "url": "https://fake-invented-site.example/x"}], "price_comparison": [{"retailer": "Fake", "product_link": "https://fake-invented-site.example/x"}]},
            search_results=[{"title": "Real", "url": "https://amazon.in/dp/B001", "domain": "amazon.in", "source_label": "Retailer Information"}],
        )
        self.assertFalse(any("fake-invented-site" in s["url"] for s in sv["sources_references"]))
        self.assertEqual(sv["price_comparison"][0]["product_link"], "")

        # Simulated AI failure in generic fallback logs cleanly and returns 503
        with patch.object(gemini_service, "get_genai_client", return_value=None):
            fail_gen = client.post(
                "/api/ai/generate",
                json={"image_path": img_url, "force_regenerate": True},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            )
            self.assertEqual(fail_gen.status_code, 503)

    def test_03_user_catalog_ownership_crud_and_exports(self):
        """Test Save, Cross-user isolation (403), Search/Filter/Pagination, Duplicate, Delete, and CSV/XLSX/JSON/PDF."""
        client_a, csrf_a = self._login(self.user_a_creds)
        client_b, csrf_b = self._login(self.user_b_creds)

        cr = client_a.post(
            "/api/products",
            json={
                "product_name": '=CMD("calc")',
                "product_title": "Editorial Ceramic Vase",
                "category": "Home Decor",
                "brand": "Atelier",
                "short_description": "Matte ceramic vase",
                "description": "Hand-finished ceramic vessel.",
                "features": ["Matte glaze"],
                "color": "Ivory",
                "material": "Ceramic",
                "specifications": {"Finish": "Matte"},
                "tags": ["vase", "decor"],
                "status": "completed",
            },
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf_a},
        )
        self.assertEqual(cr.status_code, 201, cr.get_data(as_text=True))
        pid = cr.get_json()["id"]
        self.temp_product_ids.append(pid)

        # Cross-user access blocked
        self.assertEqual(client_b.get(f"/api/products/{pid}").status_code, 403)
        self.assertEqual(
            client_b.put(
                f"/api/products/{pid}",
                json={"product_name": "Hacked"},
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf_b},
            ).status_code,
            403,
        )
        self.assertEqual(
            client_b.delete(
                f"/api/products/{pid}",
                headers={"Origin": "http://localhost", "X-CSRF-Token": csrf_b},
            ).status_code,
            403,
        )

        # Search + filter + pagination
        lst = client_a.get("/api/products?search=Atelier&category=Home+Decor&page=1&per_page=10").get_json()
        self.assertEqual(lst["total"], 1)

        # Exports (CSV formula protection, XLSX, JSON selective fields, PDF)
        csv_r = client_a.get(f"/api/export/csv?ids={pid}&fields=basic,seo")
        self.assertEqual(csv_r.status_code, 200)
        self.assertIn("'=CMD", csv_r.get_data(as_text=True))

        xlsx_r = client_a.get(f"/api/export/xlsx?ids={pid}")
        self.assertEqual(xlsx_r.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_r.data))
        self.assertIn("Catalog Products", wb.sheetnames)

        json_r = client_a.get(f"/api/export/json?ids={pid}&fields=basic")
        self.assertEqual(json_r.status_code, 200)
        jdata = json_r.get_json()
        self.assertEqual(len(jdata["products"]), 1)
        self.assertNotIn("seo_title", jdata["products"][0])

        pdf_r = client_a.get(f"/api/export/pdf/{pid}")
        self.assertEqual(pdf_r.status_code, 200)
        self.assertTrue(pdf_r.data.startswith(b"%PDF-"))

        # Duplicate + Delete
        dup = client_a.post(f"/api/products/{pid}/duplicate", headers={"Origin": "http://localhost", "X-CSRF-Token": csrf_a})
        self.assertEqual(dup.status_code, 201)
        dup_id = dup.get_json()["id"]
        self.temp_product_ids.append(dup_id)

        del_r = client_a.delete(f"/api/products/{dup_id}", headers={"Origin": "http://localhost", "X-CSRF-Token": csrf_a})
        self.assertEqual(del_r.status_code, 200)

    def test_04_admin_overview_users_logs_and_settings(self):
        """Test Admin Overview, 7d/30d/custom chart, User management, Logs, and System settings."""
        admin, csrf = self._login(self.admin_creds)

        ov7 = admin.get("/api/admin/overview?days=7")
        self.assertEqual(ov7.status_code, 200)
        self.assertEqual(len(ov7.get_json()["chart"]), 7)

        ov30 = admin.get("/api/admin/overview?days=30")
        self.assertEqual(len(ov30.get_json()["chart"]), 30)

        ov_cust = admin.get("/api/admin/overview?start=2026-12-01&end=2026-12-05")
        self.assertEqual(len(ov_cust.get_json()["chart"]), 5)

        # User search & limit update
        users = admin.get(f"/api/admin/users?search={self.user_a_creds['username']}").get_json()["users"]
        self.assertEqual(len(users), 1)
        uid_a = users[0]["id"]
        upd_u = admin.put(
            f"/api/admin/users/{uid_a}",
            json={"generation_limit": 250},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(upd_u.status_code, 200)

        # Logs never leak API keys
        logs = admin.get("/api/admin/logs").get_json()
        self.assertIn("items", logs)
        logs_text = json.dumps(logs)
        if Config.GEMINI_API_KEY:
            self.assertNotIn(Config.GEMINI_API_KEY, logs_text)

        # Settings update
        set_r = admin.put(
            "/api/admin/settings",
            json={"app_name": "Catalog Studio Pro", "max_upload_mb": "12"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertEqual(set_r.status_code, 200)
        self.assertEqual(set_r.get_json()["settings"]["app_name"], "Catalog Studio Pro")


if __name__ == "__main__":
    unittest.main(verbosity=2)
