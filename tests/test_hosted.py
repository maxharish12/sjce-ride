"""Exercise the hosted adapter without writing to a real Blob store."""

import unittest, os, secrets, base64, sqlite3, zlib
from admin_portal import admin
from unittest.mock import patch
from api import index
from student_teacher_driver import ride


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.files = {}
        self.env = {"HTTP_X_RIDE_SPACE": "a" * 48, "REMOTE_ADDR": self._testMethodName}
        self.conflict = False
        mock = patch.object(index, "stored_request", self.request)
        mock.start()
        self.addCleanup(mock.stop)

    def request(self, path, body=None, etag=None):
        old, version = self.files.get(path, (None, None))
        if body is None:
            return old, version
        if self.conflict:
            self.conflict = False
            raise index.Conflict()
        self.assertEqual(version, etag)
        self.files[path] = body, (version or 0) + 1

    def call(self, action, session="", **params):
        return index.run(
            action,
            {"direction": "college", **params},
            {**self.env, "HTTP_AUTHORIZATION": "Bearer " + session},
        )

    def setup_office(self):
        self.key = secrets.token_urlsafe(36)
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        env = patch.dict(os.environ, RIDE_SETUP_KEY=self.key, RIDE_PREVIEW_SETUP_KEY=self.key)
        env.start()
        self.addCleanup(env.stop)
        setup_time = ride.now()
        self.info = dict(
            key=self.key,
            email="office@example.org",
            id="OFFICE",
            name="Transport Office",
            secret=secret,
            password="Initial-password-only",
            code=admin.totp(secret, setup_time // 30 - 1),
        )
        # Avoid rotating into a new 30-second window while hashing the fixture password.
        with patch.object(ride, "now", return_value=setup_time):
            self.call("setup", **self.info)
        return self.call(
            "login",
            role="admin",
            scope="Super Administrator",
            id="OFFICE",
            email=self.info["email"],
            password=self.info["password"],
            code=admin.totp(secret, ride.now() // 30),
        )["token"]

    def route(self, a):
        self.call(
            "admin-route",
            a,
            route="04",
            college="07:10",
            home="16:00",
            stops="Lake | 12.84 | 80.14\nSJCE Campus | 12.8698 | 80.2196",
        )
        self.call("admin-bus", a, bus="12", plate="TN 00 XX 0000")

    def snapshot(self, path="college/v1/transport.bin"):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(zlib.decompress(self.files[path][0]))
        return db

    def test_existing_hosted_snapshot_is_upgraded_once(self):
        # Recreate the previous hosted layout, including the administrators table.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript((ride.ROOT / "shared/schema.sql").read_text())
        db.executescript("DROP TABLE auth_attempts; DROP TABLE security_log; DROP TABLE stop_changes;")
        new_columns = {
            "sessions": {"device", "ip", "created"},
            "trips": {"gps_ts"},
            "case_state": {"verified_at", "verified_by"},
        }
        for table, columns in new_columns.items():
            for column in columns:
                db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        password = secrets.token_urlsafe(20)
        with db:
            db.execute(
                "INSERT INTO users(id,role,name,hash) VALUES('RIDER','student','Rider',?)",
                (ride.password(password),),
            )
            db.execute(
                "INSERT INTO sessions VALUES(?, 'RIDER', ?)",
                (ride.digest("previous-session"), ride.now() + 600),
            )
        self.files["college/v1/transport.bin"] = zlib.compress(db.serialize()), 1
        self.conflict = True
        login = dict(role="student", id="RIDER", password=password)
        # Even a read-only first request must save the migration after a retry.
        devices = self.call("devices", "previous-session")["devices"]
        self.assertTrue(devices[0]["current"])
        upgraded = self.snapshot()
        self.assertEqual(
            upgraded.execute("SELECT COUNT(*) FROM stop_changes").fetchone()[0], 0
        )
        for table, expected in new_columns.items():
            columns = {r[1] for r in upgraded.execute(f"PRAGMA table_info({table})")}
            self.assertTrue(expected <= columns)
        self.assertEqual(
            upgraded.execute("SELECT count(*) FROM sessions").fetchone()[0], 1
        )
        with patch.object(
            ride, "init", side_effect=AssertionError("Repeated migration")
        ):
            self.assertEqual(self.call("login", **login)["role"], "student")

    def test_hosted_lockout_survives_reloads_and_write_conflict(self):
        self.setup_office()
        login = dict(
            role="admin",
            id="OFFICE",
            email=self.info["email"],
            scope="Super Administrator",
            password=self.info["password"],
        )
        self.conflict = True
        # A failed second factor and password failures share one counter.
        with self.assertRaises(ride.Problem) as error:
            self.call("login", **login, code="invalid")
        self.assertEqual(error.exception.status, 401)
        self.assertEqual(error.exception.attempts_left, 4)
        for left in range(3, -1, -1):
            with self.assertRaises(ride.Problem) as error:
                self.call("login", **{**login, "password": "incorrect"})
            self.assertEqual(error.exception.status, 401)
            self.assertEqual(error.exception.attempts_left, left)
        snapshot = self.snapshot()
        self.assertEqual(
            snapshot.execute("SELECT count FROM auth_attempts").fetchall(), [(5,)]
        )
        self.assertEqual(
            snapshot.execute(
                "SELECT count(*) FROM security_log WHERE event='admin_2fa_failed'"
            ).fetchone()[0],
            1,
        )
        with self.assertRaises(ride.Problem) as error:
            self.call("login", **login)
        self.assertEqual(error.exception.status, 429)
        later = ride.now() + 901
        with patch.object(ride, "now", return_value=later), patch.object(
            index.server, "now", return_value=later
        ):
            code = admin.totp(self.info["secret"], later // 30)
            self.assertEqual(self.call("login", **login, code=code)["role"], "admin")
        self.assertEqual(
            self.snapshot().execute("SELECT count(*) FROM auth_attempts").fetchone()[0],
            0,
        )

    def test_first_run_only_contains_published_services(self):
        with self.assertRaises(ride.Problem):
            self.call("login", role="student", id="22CS1048", password="RideDemo!26")
        with self.assertRaises(ride.Problem):
            self.call("setup", key="wrong")
        self.assertFalse(self.files)
        token = self.setup_office()
        s = self.call("admin-state", token)
        self.assertEqual(len(s["routes"]), 57)
        for key in ("buses", "trips", "cases", "holds", "pending"):
            self.assertFalse(s[key])
        with self.assertRaises(ride.Problem):
            self.call("setup", **self.info)
        with self.assertRaises(ride.Problem):
            self.call("admin-example", token)
        with self.assertRaises(ride.Problem):
            self.call(
                "admin-route",
                token,
                route="02",
                stops="stop | 15 | 202",
                college="08:00",
                home="15:30",
            )
        self.assertEqual(self.call("admin-state", token)["routes"], s["routes"])
        self.assertIsNone(ride.REQUEST_DB.get())

    def test_activation_revoke(self):
        a = self.setup_office()
        self.route(a)
        key = self.call(
            "admin-enrol",
            a,
            role="student",
            uid="ABC123",
            name="Rider",
            route="04",
            stop="Lake",
        )["activation"]
        new = self.call("admin-reissue", a, uid="ABC123")["activation"]
        pw = "Private password 235"
        with self.assertRaises(ride.Problem):
            self.call("activate", token=key, password=pw)
        for role, uid in (("student", "OTHER"), ("teacher", "ABC123")):
            with self.assertRaisesRegex(ride.Problem, "Check your role"):
                self.call("activate", token=new, password=pw, role=role, id=uid)
        self.call("activate", token=new, password=pw, role="student", id="abc123")
        with self.assertRaises(ride.Problem):
            self.call("activate", token=new, password=pw)
        person = self.call("login", role="student", id="ABC123", password=pw)["token"]
        with self.assertRaises(ride.Problem):
            self.call("admin-enrol", person, role="driver")
        self.call("admin-disable", a, uid="ABC123")
        with self.assertRaises(ride.Problem):
            self.call("state", person)

    def test_shared_ride_and_conflict_retry(self):
        a = self.setup_office()
        self.route(a)
        roles = {}
        for role, uid in (
            ("teacher", "FAC001"),
            ("driver", "9000000011"),
            ("student", "ABC123"),
        ):
            key = self.call(
                "admin-enrol",
                a,
                role=role,
                uid=uid,
                name=role,
                route="04",
                stop="Lake",
                bus="12",
            )["activation"]
            pw = "Test account only 5681"
            self.call("activate", token=key, password=pw)
            self.env.pop("HTTP_X_RIDE_SPACE", None)
            roles[role] = self.call("login", role=role, id=uid, password=pw)["token"]
        d = roles["driver"]
        self.call("start", d, routes=["04"], bus="12")
        self.conflict = True
        self.call("pickup", roles["teacher"], status="waiting")
        self.call("pickup", roles["student"], status="waiting")
        self.assertEqual(
            self.call("state", d)["counts"]["Lake"], dict(teacher=1, student=1)
        )
        self.assertEqual(self.call("state", roles["teacher"])["trip"]["bus"], "12")
        self.call("report", roles["student"], kind="Overcrowding", details="Full bus")
        self.assertEqual(
            self.call("admin-state", a)["cases"][0]["kind"], "Overcrowding"
        )
        self.assertEqual(len(self.files), 1)
        self.call("logout", d)
        with self.assertRaises(ride.Problem):
            self.call("state", d)

    def test_preview_sign_in_and_office_are_isolated(self):
        self.enterContext(patch.dict(
            os.environ, VERCEL_ENV="preview", BLOB_READ_WRITE_TOKEN="mock",
            DATABASE_URL="postgresql://127.0.0.1:1/college", RIDE_DOMAIN="example.org",
            SMTP_HOST="mail", SMTP_USER="user", SMTP_PASSWORD="pass", SMTP_FROM="from",
        ))
        import json
        from io import BytesIO

        # Reproduce the browser's startup request under Vercel's preview flag.
        response = []
        payload = index.app(
            dict(PATH_INFO="/api/config", HTTP_HOST="preview.vercel.app",
                 HTTP_ORIGIN="https://preview.vercel.app", REQUEST_METHOD="POST",
                 CONTENT_TYPE="application/json", CONTENT_LENGTH="2",
                 **{"wsgi.input": BytesIO(b"{}")}),
            lambda status, headers: response.append(status),
        )
        self.assertEqual(response, ["200 OK"])
        self.assertFalse(json.loads(b"".join(payload))["registration"])
        with patch.dict(os.environ, RIDE_SETUP_KEY="x"*40):
            with self.assertRaises(ride.Problem) as denied:
                self.call("setup", key="x"*40)
            self.assertEqual(denied.exception.status, 403)
        token = self.setup_office()
        self.route(token)
        self.assertTrue(self.call("admin-state", token)["routes"])
        self.assertEqual(set(self.files), {"preview/bus2/transport.bin"})
        with patch.dict(os.environ, VERCEL_ENV="production", DATABASE_URL=""):
            with self.assertRaises(ride.Problem):
                self.call("admin-state", token)
        with patch.dict(os.environ, BLOB_READ_WRITE_TOKEN=""):
            with self.assertRaises(ride.Problem) as missing:
                self.call("login", role="student", id="X", password="invalid")
            self.assertEqual(missing.exception.status, 503)

    @patch.dict(os.environ, VERCEL_ENV="preview", BLOB_READ_WRITE_TOKEN="mock")
    def test_preview_trip_login_never_reads_college_records(self):
        import json

        config = dict(expires=ride.now()+600, network=json.loads(
            (ride.ROOT / "tests/network.json").read_text()), accounts={})
        password = secrets.token_urlsafe(20)
        for role in ("student", "teacher", "driver"):
            config["accounts"][role.upper()] = dict(
                name=role, role=role, hash=ride.password(password),
                route="04", stop="Perumbakkam", buses="12")
        with patch.dict(os.environ, RIDE_TRIAL=json.dumps(config), RIDE_PREVIEW_TRIAL=""):
            self.assertIsNone(index.practice_config())
        with patch.dict(os.environ, RIDE_PREVIEW_TRIAL=json.dumps(config)), patch.object(
            index, "stored_request", wraps=self.request
        ) as storage:
            for role in ("student", "teacher", "driver"):
                token = self.call("login", role=role, id=role, password=password)["token"]
                self.assertEqual(self.call("state", token)["user"]["role"], role)
            with self.assertRaises(ride.Problem):
                self.call("login", role="student", id="student", password="bad")
            self.assertTrue(all(call.args[0].startswith(("temporary/preview/", "preview/"))
                                for call in storage.call_args_list))
            with patch.dict(os.environ, VERCEL_ENV="production", RIDE_TRIAL=json.dumps(config)):
                with self.assertRaises(ride.Problem):
                    self.call("state", token)

    def test_practice_is_isolated_and_expires(self):
        import json

        office = self.setup_office()
        self.route(office)
        activation = self.call(
            "admin-enrol",
            office,
            role="student",
            uid="ABC123",
            route="04",
            stop="Lake",
            name="College student",
        )["activation"]
        real_password = secrets.token_urlsafe(20)
        self.call("activate", token=activation, password=real_password)
        net = json.loads((ride.ROOT / "tests/network.json").read_text())
        config = dict(expires=ride.now() + 600, network=net, accounts={})
        passwords = {}
        for role, uid in (
            ("student", "ABC123"),
            ("teacher", "FAC001"),
            ("driver", "0000000000"),
        ):
            passwords[role] = secrets.token_urlsafe(20)
            config["accounts"][uid] = dict(
                role=role,
                name=role,
                hash=ride.password(passwords[role]),
                **(
                    dict(buses="12")
                    if role == "driver"
                    else dict(route="04", stop="Perumbakkam")
                ),
            )
        with patch.dict(os.environ, RIDE_TRIAL=json.dumps(config)), patch.object(
            index.server, "deliver"
        ) as deliver:
            college = self.files["college/v1/transport.bin"]
            tokens = {}
            for uid, account in config["accounts"].items():
                role = account["role"]
                tokens[role] = self.call(
                    "login", role=role, id=uid, password=passwords[role]
                )["token"]
                self.assertTrue(tokens[role].startswith("trial."))
            d = tokens["driver"]
            self.call("start", d, routes=["04"], bus="12")
            for r in ("student", "teacher"):
                self.call("pickup", tokens[r], status="waiting")
                self.assertEqual(self.call("state", tokens[r])["trip"]["bus"], "12")
            self.assertEqual(
                self.call("state", d)["counts"]["Perumbakkam"],
                dict(student=1, teacher=1),
            )
            self.call("report", d, kind="Delay", details="Testing")
            deliver.assert_not_called()
            self.assertEqual(self.files["college/v1/transport.bin"], college)
            self.assertFalse(self.call("admin-state", office)["cases"])
            self.assertEqual(len(self.files), 2)
            for op, token in (
                ("admin-state", d),
                ("setup", d),
                ("state", "trial." + office),
                ("state", d.removeprefix("trial.")),
                ("state", "trial.unknown"),
            ):
                with self.assertRaises(ride.Problem):
                    self.call(op, token)
            with self.assertRaises(ride.Problem):
                self.call("login", role="student", id="ABC123", password="wrong")
            # A practice lock must not prevent login to the separate college account.
            path = index.practice_config()["path"]
            practice = self.snapshot(path)
            with practice:
                practice.execute(
                    "UPDATE auth_attempts SET locked_until=? WHERE key=?",
                    (ride.now() + 600, index.security.lockout_key("student", "ABC123")),
                )
            self.assertEqual(practice.total_changes, 1)
            self.request(path, zlib.compress(practice.serialize()), self.files[path][1])
            real = self.call(
                "login", role="student", id="ABC123", password=real_password
            )["token"]
            self.assertEqual(self.call("state", real)["user"]["stop"], "Lake")
            with patch.object(ride, "now", return_value=config["expires"]):
                with self.assertRaises(ride.Problem):
                    self.call("state", d)
                with self.assertRaises(ride.Problem):
                    self.call(
                        "login",
                        role="driver",
                        id="0000000000",
                        password=passwords["driver"],
                    )
            self.call("logout", d)
            with self.assertRaises(ride.Problem):
                self.call("state", d)
        with self.assertRaises(ride.Problem):
            self.call("state", tokens["teacher"])
