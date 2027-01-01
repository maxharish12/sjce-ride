"""Security verification tests covering auth, RBAC, IDOR, XSS, SQLi, GPS, headers, backups, and abuse limits."""

from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from admin_portal import admin
from api import index
import server
from shared import security
from student_teacher_driver import ride
from tests import fixtures


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "college.sqlite3"
        self.patches = [
            patch.object(ride, "DB", self.db_path),
            patch.dict(server.LIMIT, clear=True),
            patch.dict(os.environ, {"RIDE_QUIET_SECURITY_LOGS": "1"}, clear=False),
        ]
        for p in self.patches:
            p.start()
        security.LIMITER.clear()
        fixtures.seed()

    def tearDown(self):
        security.LIMITER.clear()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def login(self, role, uid, pw="RideDemo!26", ip="10.0.0.1", user_agent="", **extra):
        return server.auth(
            "login", dict(role=role, id=uid, password=pw, **extra), ip=ip, user_agent=user_agent
        )["token"]

    def call_http(self, path, method="GET", body=None, headers=None, app=server.app):
        payload = json.dumps(body).encode() if body is not None else b""
        env = {
            "PATH_INFO": path,
            "REQUEST_METHOD": method,
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(payload)),
            "wsgi.input": BytesIO(payload),
            "REMOTE_ADDR": "10.0.0.99",
            "HTTP_HOST": "127.0.0.1:8765",
        }
        if headers:
            env.update(headers)
        meta = []
        raw = b"".join(app(env, lambda s, h: meta.append((int(s[:3]), dict(h)))))
        return meta[0][0], meta[0][1], raw

    def test_security_headers_and_cors_csrf(self):
        for target_app in (server.app, index.app):
            with self.subTest(app=target_app.__module__):
                code, headers, _ = self.call_http(
                    "/api/config", method="POST", body={}, app=target_app
                )
                self.assertEqual(code, 200)
                self.assertEqual(headers["X-Frame-Options"], "DENY")
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertIn("max-age=31536000", headers["Strict-Transport-Security"])
                self.assertIn("geolocation=(self)", headers["Permissions-Policy"])
                self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
                self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

                # Cross-origin POST must be rejected (CSRF / unauthorized CORS)
                code, _, _ = self.call_http(
                    "/api/config",
                    method="POST",
                    body={},
                    headers={"HTTP_ORIGIN": "https://evil.example"},
                    app=target_app,
                )
                self.assertEqual(code, 403)

                # Same-origin POST allowed
                code, headers, _ = self.call_http(
                    "/api/config",
                    method="POST",
                    body={},
                    headers={"HTTP_ORIGIN": "http://127.0.0.1:8765"},
                    app=target_app,
                )
                self.assertEqual(code, 200)
                self.assertEqual(
                    headers["Access-Control-Allow-Origin"], "http://127.0.0.1:8765"
                )

    def test_sensitive_paths_and_source_maps_blocked(self):
        for path in (
            "/app.js.map",
            "/assets/leaflet.js.map",
            "/.env",
            "/.git/config",
            "/server.py",
            "/shared/security.py",
            "/shared/schema.sql",
            "/data/college.sqlite3",
            "/assets/../../server.py",
            "/views/home.html%00.css",
        ):
            with self.subTest(path=path):
                code, _, _ = self.call_http(path)
                self.assertEqual(code, 404)

    def test_remaining_attempts_and_reset(self):
        login = dict(role="student", id="22CS1048", password="wrong")
        def attempt(app, payload):
            code, _, raw = self.call_http("/api/login", "POST", payload, app=app)
            self.assertEqual(code, 401)
            return json.loads(raw)

        # Both HTTP entry points use the same counter and response shape.
        with patch.object(index, "run", side_effect=server.api):
            first = attempt(index.app, login)
            self.assertEqual(first["attemptsLeft"], 4)
            self.assertEqual(first, attempt(server.app, {**login, "id": "UNASSIGNED"}))
            self.assertEqual(attempt(server.app, {**login, "id": "22cs1048"})["attemptsLeft"], 3)
            self.assertTrue(self.login("student", login["id"]))
            self.assertEqual(first, attempt(index.app, login))

    def test_account_lockout_and_audit_log(self):
        start = ride.now()
        clock = patch.object(server, "now", return_value=start)
        mocked_now = clock.start()
        self.addCleanup(clock.stop)
        for left in range(4, -1, -1):
            with self.assertRaises(ride.Problem) as ctx:
                self.login("student", "22CS1048", pw="wrong-password", ip="10.0.0.5")
            self.assertEqual(ctx.exception.status, 401)
            self.assertEqual(ctx.exception.attempts_left, left)
            if left == 1:
                self.assertIn("1 attempt left.", str(ctx.exception))
            elif left == 0:
                self.assertIn("15 minutes", str(ctx.exception))
                self.assertEqual(ctx.exception.retry_seconds, 900)
        mocked_now.return_value = start + 840
        # 6th attempt even with correct password must be locked (429)
        with self.assertRaises(ride.Problem) as ctx:
            self.login("student", "22CS1048", pw="RideDemo!26", ip="10.0.0.5")
        self.assertEqual(ctx.exception.status, 429)
        self.assertIn("1 minute.", str(ctx.exception))
        self.assertEqual(ctx.exception.attempts_left, 0)
        mocked_now.return_value = start + 900
        with self.assertRaises(server.LoginFailure) as expired:
            self.login("student", "22CS1048", pw="wrong-password")
        self.assertEqual(expired.exception.attempts_left, 4)
        with ride.database() as c:
            events = [r[0] for r in c.execute("SELECT event FROM security_log ORDER BY id")]
        self.assertIn("login_failed", events)
        self.assertIn("login_locked", events)

    def test_sql_injection_and_null_byte_rejection(self):
        for payload in ("' OR 1=1 --", "22CS1048' UNION SELECT * FROM users --", "22CS1048\x00"):
            with self.subTest(payload=payload):
                with self.assertRaises(ride.Problem) as ctx:
                    self.login("student", payload, pw="RideDemo!26")
                self.assertEqual(ctx.exception.status, 401)
        # Parameterized report storage survives SQLi payload untouched
        tok = self.login("student", "22CS1048")
        sqli_text = "x'); DROP TABLE users; -- <script>alert(1)</script>"
        with ride.database() as c:
            res = ride.operate(
                c, tok, "report", dict(kind="Safety", details=sqli_text)
            )
            row = ride.one(c, "SELECT details FROM reports WHERE id=?", res["id"])
            self.assertEqual(row["details"], sqli_text)
            self.assertGreaterEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 5)

    def test_bearer_token_validation_and_revocation(self):
        for bad in ("", "Basic abcdef", "Bearer short", "Bearer bad token with spaces", "Bearer " + "a" * 300):
            with self.subTest(bad=bad):
                self.assertIsNone(security.extract_bearer_token(bad))
        tok = self.login("student", "22CS1048")
        self.assertEqual(security.extract_bearer_token("Bearer " + tok), tok)
        with ride.database() as c:
            ride.operate(c, tok, "logout", {})
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, tok, "state", {})
            self.assertEqual(ctx.exception.status, 401)

    def test_rbac_idor_and_audit_logging(self):
        student = self.login("student", "22CS1048")
        driver = self.login("driver", "9000000012")
        with ride.database() as c:
            # Student cannot start a trip (driver only)
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, student, "start", dict(routes=["04"], bus="12"))
            self.assertEqual(ctx.exception.status, 403)
            # Student cannot access admin endpoint
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, student, "admin-state", {})
            self.assertEqual(ctx.exception.status, 403)
            # Student cannot hold a pickup at another stop (IDOR)
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, student, "pickup", dict(stop="Tambaram", status="waiting"))
            self.assertEqual(ctx.exception.status, 403)
            # Driver cannot submit a rider pickup
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, driver, "pickup", dict(status="waiting"))
            self.assertEqual(ctx.exception.status, 403)
            events = {r[0] for r in c.execute("SELECT event FROM security_log")}
            self.assertTrue(
                {"unauthorized_driver_action", "unauthorized_admin_access", "idor_stop_attempt"} <= events
            )

    def test_support_staff_cannot_view_security_or_gps(self):
        with ride.database() as c:
            c.execute(
                "INSERT INTO users(id,name,role,email,hash) VALUES('SUP-1','Support','admin','sup@example.test',?)",
                (ride.password("RideDemo!26"),),
            )
            secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
            c.execute(
                "INSERT INTO administrators(uid,scope,secret) VALUES('SUP-1','Support Staff',?)",
                (secret,),
            )
        tok = self.login(
            "admin",
            "SUP-1",
            scope="Support Staff",
            email="sup@example.test",
            code=admin.totp(secret, ride.now() // 30),
        )
        with ride.database() as c:
            st = ride.operate(c, tok, "admin-state", {})
            self.assertNotIn("security", st)
            self.assertNotIn("trips", st)
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, tok, "admin-security", {})
            self.assertEqual(ctx.exception.status, 403)

    def test_gps_validation_replay_jump_geofence_and_masking(self):
        driver = self.login("driver", "9000000012")
        student = self.login("student", "22CS1048")
        ts = ride.now()
        with ride.database() as c:
            trip = ride.operate(
                c, driver, "start", dict(direction="college", routes=["04"], bus="12")
            )["trip"]
            base = dict(trip=trip["id"], idx=0, direction="college")
            # Invalid NaN / out-of-range
            for bad in (
                dict(lat=float("nan"), lon=80.12, accuracy=10, timestamp=ts),
                dict(lat=120.0, lon=80.12, accuracy=10, timestamp=ts),
                dict(lat=12.9249, lon=80.1276, accuracy=-5, timestamp=ts),
                # Outside geofence (>150 km from Chennai stops)
                dict(lat=28.6139, lon=77.2090, accuracy=10, timestamp=ts),
                # Expired / far-future timestamp
                dict(lat=12.9249, lon=80.1276, accuracy=10, timestamp=ts - 60),
                dict(lat=12.9249, lon=80.1276, accuracy=10, timestamp=ts + 30),
            ):
                with self.assertRaises(ride.Problem):
                    ride.operate(c, driver, "gps", {**base, **bad})

            # Valid initial GPS fix
            ride.operate(
                c, driver, "gps", {**base, "lat": 12.9249, "lon": 80.1276, "accuracy": 80, "timestamp": ts - 5}
            )
            # Replay attack: same or older timestamp rejected
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(
                    c, driver, "gps", {**base, "lat": 12.9249, "lon": 80.1276, "accuracy": 80, "timestamp": ts - 5}
                )
            self.assertIn("replayed", str(ctx.exception).lower())
            # Unrealistic jump (>55 m/s over >500m) rejected
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(
                    c, driver, "gps", {**base, "lat": 12.9781, "lon": 80.2183, "accuracy": 20, "timestamp": ts - 2}
                )
            self.assertIn("jump", str(ctx.exception).lower())
            # Rider state never exposes gps_ts, driver ID, or deadline
            rider_trip = ride.operate(c, student, "state", dict(direction="college"))["trip"]
            self.assertNotIn("gps_ts", rider_trip)
            self.assertNotIn("driver", rider_trip)
            self.assertNotIn("deadline", rider_trip)

    def test_report_spam_and_rate_limiter_bounds(self):
        tok = self.login("student", "22CS1048")
        with ride.database() as c:
            for i in range(6):
                ride.operate(c, tok, "report", dict(kind="Other", details=f"Issue {i}"))
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, tok, "report", dict(kind="Other", details="Spam"))
            self.assertEqual(ctx.exception.status, 429)
        limiter = security.RateLimiter(max_keys=5)
        for i in range(20):
            limiter.allow("api", f"ip-{i}", 10, 60)
        self.assertLessEqual(len(limiter._buckets), 5)

    def test_redaction_and_encryption_integrity(self):
        raw = {"password": "secret", "nested": {"token": "abc", "note": "Bearer xyz123456"}}
        cleaned = security.redact(raw)
        self.assertEqual(cleaned["password"], "[REDACTED]")
        self.assertEqual(cleaned["nested"]["token"], "[REDACTED]")
        self.assertIn("[REDACTED]", cleaned["nested"]["note"])
        self.assertNotIn("xyz123456", cleaned["nested"]["note"])

        key = security.generate_encryption_key()
        ct = security.encrypt_value("JBSWY3DPEHPK3PXP", key)
        self.assertTrue(ct.startswith("enc:v1:"))
        self.assertEqual(security.decrypt_value(ct, key), "JBSWY3DPEHPK3PXP")
        # Tampering must fail integrity check
        tampered = ct[:-2] + ("AA" if ct[-2:] != "AA" else "BB")
        with self.assertRaises(ValueError):
            security.decrypt_value(tampered, key)

    def test_backup_verify_and_retention_cleanup(self):
        backup_file = Path(self.tmp.name) / "backups" / "ride-backup.sqlite3"
        meta = security.backup_database(self.db_path, backup_file)
        self.assertTrue(backup_file.is_file())
        self.assertEqual(len(meta["sha256"]), 64)
        check = security.verify_backup(backup_file)
        self.assertTrue(check["ok"], check)
        self.assertEqual(check["integrity"], "ok")

        # Verify retention masks ended trip GPS coords & purges expired sessions/logs
        old_ts = ride.now() - 10 * 86400
        with ride.database() as c:
            c.execute("INSERT INTO sessions(token,uid,expires) VALUES('oldtok','22CS1048',?)", (ride.now() - 100,))
            c.execute(
                """INSERT INTO trips(driver,day,direction,slot,bus,path,phase,started,ended,lat,lon,gps,gps_ts,updated)
                   VALUES('9000000012','2026-01-01','college','07:20','12','[]','ended',?,?,12.9,80.2,?,?,?)""",
                (old_ts - 600, old_ts, old_ts, old_ts, old_ts),
            )
            security.cleanup_stale_data(c, ride.now())
            self.assertIsNone(ride.one(c, "SELECT token FROM sessions WHERE token='oldtok'"))
            trip = ride.one(c, "SELECT lat,lon,gps,gps_ts FROM trips WHERE ended=?", old_ts)
            self.assertEqual(trip, {"lat": None, "lon": None, "gps": None, "gps_ts": None})

    def test_device_management_and_admin_revoke(self):
        s1 = self.login("student", "22CS1048", ip="10.0.1.1", user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/120.0")
        s2 = self.login("student", "22CS1048", ip="10.0.1.2", user_agent="Mozilla/5.0 (iPhone) Safari/604.1")
        other = self.login("student", "22CS1049", ip="10.0.1.3")
        with ride.database() as c:
            devices = ride.operate(c, s1, "devices", {})["devices"]
            self.assertEqual(len(devices), 2)
            self.assertTrue(any(d["current"] for d in devices))
            self.assertTrue(any("Chrome" in d["device"] for d in devices))
            self.assertTrue(any("Safari" in d["device"] for d in devices))
            target_id = next(d["id"] for d in devices if not d["current"])
            # Other student cannot revoke someone else's device (IDOR)
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, other, "revoke-device", dict(id=target_id))
            self.assertEqual(ctx.exception.status, 404)
            # Owner can revoke their own other device
            ride.operate(c, s1, "revoke-device", dict(id=target_id))
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, s2, "state", {})
            self.assertEqual(ctx.exception.status, 401)

    def test_automated_incident_response_on_burst(self):
        tok = self.login("student", "22CS1048")
        with ride.database() as c:
            for _ in range(3):
                with self.assertRaises(ride.Problem) as ctx:
                    ride.operate(c, tok, "pickup", dict(stop="Tambaram", status="waiting"))
                self.assertEqual(ctx.exception.status, 403)
            events = [r[0] for r in c.execute("SELECT event FROM security_log ORDER BY id")]
            self.assertIn("automated_response", events)
            # Session must have been automatically revoked by containment
            with self.assertRaises(ride.Problem) as ctx:
                ride.operate(c, tok, "state", {})
            self.assertEqual(ctx.exception.status, 401)

    def test_emergency_verification_workflow(self):
        with ride.database() as c:
            secret = ride.one(
                c, "SELECT secret FROM administrators WHERE uid=?", fixtures.DEMO_ID
            )["secret"]
        adm = self.login(
            "admin",
            fixtures.DEMO_ID,
            scope="Super Administrator",
            email="transport.admin@example.test",
            code=admin.totp(secret, ride.now() // 30),
        )
        driver = self.login("driver", "9000000012")
        with ride.database() as c:
            ride.operate(c, driver, "start", dict(direction="college", routes=["04"], bus="12"))
            rep = ride.operate(
                c, driver, "report", dict(kind="Breakdown", details="Engine stopped near Medavakkam.")
            )
            st = ride.operate(
                c,
                adm,
                "admin-case",
                dict(id=rep["id"], op="Verify", revision=0, text="Confirmed by driver call."),
            )
            case = next(r for r in st["cases"] if r["id"] == rep["id"])
            self.assertEqual(case["verified_by"], fixtures.DEMO_ID)
            self.assertIsNotNone(case["verified_at"])
            self.assertTrue(case["urgent"])
            self.assertIn("security", st)
            self.assertIn("sessions", st)
            self.assertIn("locked", st)

    def test_no_dangerous_js_sinks(self):
        for rel in (
            "student_teacher_driver/frontend/app.js",
            "admin_portal/frontend/admin.js",
            "shared/assets/ride-map.js",
        ):
            src = (ride.ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("eval(", src, rel)
            self.assertNotIn("new Function", src, rel)
            self.assertNotIn("document.write", src, rel)


if __name__ == "__main__":
    unittest.main()
