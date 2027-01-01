"""Cross-role office workflows, privileges and upgrade coverage."""

import base64, json, secrets, sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from admin_portal import admin
import server
from student_teacher_driver import ride
from tests import fixtures


class OfficeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old = ride.DB
        ride.DB = Path(cls.temp.name) / "base.db"
        fixtures.seed()
        with ride.database() as c:
            for token, uid in [
                ("a", fixtures.DEMO_ID),
                ("s", "22CS1048"),
                ("f", "FAC-402"),
                ("d", "9000000012"),
                ("b", "9000000008"),
            ]:
                c.execute(
                    "INSERT INTO sessions(token,uid,expires) VALUES(?,?,?)",
                    (ride.digest(token), uid, ride.now() + 3600),
                )
        cls.base = ride.DB

    @classmethod
    def tearDownClass(cls):
        ride.DB = cls.old
        cls.temp.cleanup()

    def setUp(self):
        self.enterContext(
            patch.object(ride.security, "LIMITER", ride.security.RateLimiter())
        )
        ride.DB = Path(self.temp.name) / (self._testMethodName + ".db")
        with sqlite3.connect(self.base) as src, sqlite3.connect(ride.DB) as dest:
            src.backup(dest)
        src.close()
        dest.close()

    def call(self, token="a", action="admin-state", **params):
        with ride.database() as c:
            return ride.operate(c, token, action, {"direction": "college", **params})

    def change(self, rid, rev, op, **p):
        return self.call("a", "admin-case", id=rid, revision=rev, op=op, **p)

    def test_permissions(self):
        for role in ("s", "d", "f"):
            for action in (
                "admin-state",
                "admin-account",
                "admin-case",
                "admin-announce",
                "admin-example",
            ):
                with self.assertRaises(ride.Problem) as ex:
                    self.call(role, action)
                self.assertEqual(ex.exception.status, 403)
        with self.assertRaises(ride.Problem):
            self.call("a", "pickup", status="waiting")
        fixtures.trip()
        with ride.database() as c:
            c.execute("UPDATE administrators SET scope='Support Staff'")
        state = self.call()
        self.assertNotIn("trips", state)
        self.assertNotIn("pending", state)
        self.assertEqual([r["area"] for r in state["cases"]], ["queries"])
        with self.assertRaises(ride.Problem):
            self.change(3, 0, "Resolve", confirmed=True, text="No")
        with self.assertRaises(ride.Problem):
            self.call("a", "admin-announce", trip=1, text="No")

    def test_reports_and_notes(self):
        self.call("s", "report", kind="Safety", details="Handle is loose")
        self.assertTrue(self.call()["cases"][0]["urgent"])
        self.change(1, 0, "Internal note", text="Office only")
        with self.assertRaises(ride.Problem) as ex:
            self.change(1, 0, "Reply", text="outdated")
        self.assertEqual(ex.exception.status, 409)
        self.change(1, 1, "Reply", text="Inspection booked")
        self.change(1, 2, "Resolve", text="Repaired")
        student = self.call("s", "state")
        self.assertEqual(student["reports"][0]["status"], "Resolved")
        self.assertIn("Inspection booked", str(student["messages"]))
        self.assertNotIn("Office only", str(student))
        self.assertNotIn("Inspection booked", str(self.call("f", "state")))
        self.assertEqual(len(self.call()["cases"][0]["log"]), 3)

    def test_stop_approval(self):
        day = ride.DAY(ride.now())
        self.call(
            "s",
            "report",
            kind="Stop change",
            details="Staying with family · exam week",
            route="07",
            stop="Velachery",
            startDay=day,
            endDay=day,
        )
        self.assertEqual(self.call("s", "state")["user"]["stop"], "Perumbakkam")
        self.assertEqual(self.call()["cases"][0]["new_stop"], "Velachery")
        self.assertEqual(self.call()["cases"][0]["reason"], "Staying with family · exam week")
        self.assertEqual(self.call("s", "ride-pass")["stop"], "Perumbakkam")
        self.call("s", "pickup", status="waiting")
        with self.assertRaises(ride.Problem):
            self.change(1, 0, "Approve stop", confirmed=True)
        self.call("s", "pickup", status="cancelled")
        self.change(1, 0, "Approve stop", confirmed=True, stop="Tambaram")
        self.assertEqual(self.call("s", "state")["user"]["stop"], "Velachery")
        self.call("s", "pickup", status="waiting", stop="Velachery")
        self.assertEqual(self.call("d", "state")["requests"][0]["stop"], "Velachery")
        self.assertEqual(self.call("s", "ride-pass")["route"], "07")
        self.assertEqual(
            self.call("s", "state", direction="home")["boarding"], "SJCE Campus"
        )
        self.call("d", "start", routes=["07"], bus="12")
        self.assertEqual(self.call("s", "state")["trip"]["bus"], "12")
        self.assertIn("Bus 12 has started", str(self.call("s", "state")["messages"]))
        self.assertNotIn("Bus 12 has started", str(self.call("f", "state")["messages"]))

    def test_temporary_stop_dates_and_reversion(self):
        with patch.object(ride, "now", return_value=1798250400) as clock:
            now = ride.now()
            start, end = ride.DAY(now + 86400), ride.DAY(now + 172800)
            self.call(
                "f",
                "report",
                kind="Stop change",
                details="Exam duty",
                route="07",
                stop="Velachery",
                startDay=start,
                endDay=end,
            )
            self.call("d", "start", routes=["04"], bus="12")
            self.assertEqual(self.call()["cases"][0]["status"], "Resolved")
            self.assertEqual(self.call("f", "state")["user"]["stop"], "Perumbakkam")
            self.assertIsNone(self.call("f", "ride-pass")["stopFrom"])
            for i, day in enumerate([start, end], 1):
                clock.return_value = now + i * 86400
                state = self.call("f", "state")
                self.assertEqual(state["user"]["stop"], "Velachery")
                self.assertEqual(state["temporaryStop"]["until"], end)
                self.assertEqual(
                    self.call("f", "prefs", prefs=state["prefs"])["user"]["route"], "07"
                )
                card = self.call("f", "ride-pass")
                self.assertEqual((card["route"], card["stop"]), ("07", "Velachery"))
                self.assertEqual((card["stopFrom"], card["stopUntil"]), (start, end))
                self.assertNotIn("Exam duty", str(card))
                self.assertEqual(state["temporaryStop"]["since"], start)
                self.assertEqual(self.call("s", "state")["user"]["stop"], "Perumbakkam")
            clock.return_value = now + 259200
            self.assertNotIn("temporaryStop", self.call("f", "state"))
            card = self.call("f", "ride-pass")
            self.assertEqual((card["route"], card["stopFrom"], card["stopUntil"]), ("04", None, None))
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Perumbakkam")

    def test_teacher_stop_change_and_exception(self):
        with patch.object(ride, "now", return_value=1798250400) as clock:
            now = ride.now()
            today, tomorrow = ride.DAY(now), ride.DAY(now + 86400)
            fields = dict(kind="Stop change", startDay=today, endDay=tomorrow,
                          route="04", stop="Tambaram", intent="change")
            self.assertTrue(self.call("f", "report", **fields)["applied"])
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Tambaram")
            notice = self.call()["cases"][0]
            self.assertEqual((notice["kind"], notice["status"]), ("Teacher stop update", "Resolved"))
            with self.assertRaises(ride.Problem):
                self.change(notice["id"], 0, "Resolve", text="Decline")
            options = self.call("f", "stop-options")
            self.assertEqual(options["teacherPeriod"]["end_day"], tomorrow)
            self.assertIn({"route": "04", "stop": "Perumbakkam"}, options["places"])
            fields.update(route="07", stop="Velachery", details="Exam duty", endDay=today)
            with self.assertRaises(ride.Problem):
                self.call("f", "report", **fields)
            fields.update(intent="request")
            rid = self.call("f", "report", **fields)["id"]
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Tambaram")
            self.change(rid, 0, "Resolve", text="No service")
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Tambaram")
            rid = self.call("f", "report", **fields)["id"]
            self.change(rid, 0, "Approve stop", confirmed=True)
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Velachery")
            self.call("d", "start", routes=["04"], bus="12")
            self.assertNotIn("Bus 12 has started", str(self.call("f", "state")["messages"]))
            clock.return_value = now + 86400
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Tambaram")
            clock.return_value = now + 172800
            self.assertEqual(self.call("f", "ride-pass")["stop"], "Perumbakkam")
            fields.update(intent="change", startDay=ride.DAY(ride.now()), endDay=ride.DAY(ride.now()))
            self.assertTrue(self.call("f", "report", **fields)["applied"])

    def test_teacher_change_preserves_open_pickup(self):
        day = ride.DAY(ride.now())
        fields = dict(kind="Stop change", startDay=day, endDay=day,
                      route="07", stop="Velachery")
        self.call("f", "pickup", status="waiting")
        with self.assertRaises(ride.Problem):
            self.call("f", "report", **fields)
        self.call("f", "pickup", status="cancelled")
        self.call("d", "start", routes=["04"], bus="12")
        self.assertTrue(self.call("f", "report", **fields)["applied"])
        self.assertEqual(self.call("f", "ride-pass")["route"], "07")

    def test_stop_validation_and_rejection(self):
        day = ride.DAY(ride.now())
        options = self.call("f", "stop-options")["places"]
        self.assertNotIn("SJCE Campus", [r["stop"] for r in options])
        self.assertNotIn({"stop": "Perumbakkam", "route": "04"}, options)
        with self.assertRaises(ride.Problem):
            self.call("d", "stop-options")
        fields = dict(
            kind="Stop change", route="07", stop="Velachery", startDay=day, endDay=day,
            details="Temporary relocation",
        )
        for bad in [
            dict(details=""),
            dict(details="  "),
            dict(details=None),
            dict(details="a" * 801),
            dict(route="04"),
            dict(stop="SJCE Campus"),
            dict(startDay="2000-01-01"),
            dict(endDay="2000-01-01"),
            dict(endDay=""),
        ]:
            with self.assertRaises(ride.Problem):
                self.call("f", "report", **(fields | bad))
        self.call("s", "report", **fields)
        with self.assertRaises(ride.Problem):
            self.call("s", "report", **fields)
        with ride.database() as c:
            c.execute("UPDATE administrators SET scope='Support Staff'")
        with self.assertRaises(ride.Problem):
            self.change(1, 0, "Approve stop", confirmed=True)
        with ride.database() as c:
            c.execute("UPDATE administrators SET scope='Super Administrator'")
        self.change(1, 0, "Resolve", text="Bus is full")
        self.assertEqual(self.call("s", "state")["reports"][0]["status"], "Declined")
        self.assertEqual(self.call("s", "ride-pass")["stop"], "Perumbakkam")
        self.call("s", "report", **fields)

    def test_transfer(self):
        fixtures.trip()
        with self.assertRaises(ride.Problem):
            fixtures.trip()
        self.change(3, 0, "Acknowledge")
        self.change(3, 1, "Dispatch", bus="08", driver="9000000008")
        with self.assertRaises(ride.Problem):
            self.call("b", "start", routes=["07"], bus="08")
        with self.assertRaises(ride.Problem):
            self.change(3, 2, "Transfer")
        self.change(3, 2, "Transfer", confirmed=True)
        self.assertIsNone(self.call("d", "state")["trip"])
        self.assertEqual(self.call("b", "state")["counts"]["Perumbakkam"]["student"], 1)
        self.assertEqual(self.call("s", "state")["trip"]["bus"], "08")
        with self.assertRaises(ride.Problem):
            self.change(3, 3, "Resolve", text="Safe")
        self.change(3, 3, "Resolve", confirmed=True, text="Safe")
        self.assertEqual(self.call()["cases"][0]["bus"], "12")

    def test_fleet_and_notification(self):
        self.call("d", "start", bus="12", routes=["04"])
        self.call(
            "d",
            "gps",
            trip=1,
            idx=0,
            lat=12.95,
            lon=80.18,
            accuracy=10,
            timestamp=ride.now(),
        )
        self.call("f", "pickup", status="waiting")
        self.call("d", "report", kind="Delay", minutes=14, details="Traffic")
        state = self.call()
        self.assertTrue(state["trips"][0]["fresh"])
        self.assertEqual(state["holds"][0]["role"], "teacher")
        self.assertEqual(state["cases"][0]["minutes"], 14)
        self.assertEqual(state["trends"][0]["total"], 1)
        self.change(1, 0, "Notify riders", text="Route update")
        self.assertIn("Route update", str(self.call("f", "state")["messages"]))
        with patch.object(ride, "now", return_value=ride.now() + 55):
            self.assertFalse(self.call()["trips"][0]["fresh"])

    def test_approvals(self):
        with ride.database() as c:
            c.execute(
                "INSERT INTO users(id,role,name,hash,active) VALUES('F02','teacher','Test','unused',0)"
            )
        with self.assertRaises(ride.Problem):
            self.call(
                "a",
                "admin-account",
                op="Approve",
                uid="F02",
                route="04",
                stop="missing",
            )
        self.assertEqual(len(self.call()["pending"]), 1)
        self.call(
            "a",
            "admin-account",
            op="Approve",
            uid="F02",
            route="04",
            stop="Perumbakkam",
        )
        self.assertFalse(self.call()["pending"])
        with self.assertRaises(ride.Problem):
            self.call("a", "admin-account", op="Reject", uid="F02")

    def test_admin_login(self):
        args = dict(
            id=fixtures.DEMO_ID,
            email="transport.admin@example.test",
            role="admin",
            scope="Super Administrator",
            password="RideDemo!26",
        )
        with self.assertRaises(ride.Problem):
            server.auth("login", {**args, "scope": "Support Staff"})
        with self.assertRaises(ride.Problem):
            server.auth("register", args)
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        with ride.database() as c:
            c.execute("UPDATE administrators SET secret=?", (secret,))
        with self.assertRaises(ride.Problem):
            server.auth("login", args)
        args.pop("scope")
        args["code"] = admin.totp(secret, ride.now() // 30)
        self.assertTrue(server.auth("login", args)["token"])
        with self.assertRaises(ride.Problem):
            server.auth("login", args)
        with self.assertRaises(ride.Problem):
            self.call("a", "admin-example")

    def test_campus_boarding_dropoff_and_checkins(self):
        self.call("s", "pickup", status="waiting", direction="home")
        with self.assertRaises(ride.Problem):
            self.call(
                "s",
                "ready",
                method="nearby",
                direction="home",
                lat=12.9055,
                lon=80.2092,
                accuracy=8,
            )
        state = self.call(
            "s",
            "ready",
            method="nearby",
            direction="home",
            lat=12.8698,
            lon=80.2196,
            accuracy=8,
        )
        self.assertEqual(state["boarding"], "SJCE Campus")
        self.assertEqual(state["checkin"]["method"], "nearby")
        self.assertNotIn("lat", state["checkin"])
        self.call("f", "pickup", status="waiting", direction="home")
        self.call("f", "ready", method="manual", direction="home")
        d = self.call("d", "start", bus="12", routes=["04"], direction="home")
        self.assertEqual(d["readyCounts"], {"SJCE Campus": 2})
        self.assertEqual(d["counts"]["SJCE Campus"], {"student": 1, "teacher": 1})
        d = self.call("d", "arrive", trip=1, idx=0, direction="home")
        self.assertEqual(d["trip"]["deadline"] - d["trip"]["arrived"], 60)
        self.call("s", "pickup", status="boarded", direction="home")
        self.call("d", "depart", trip=1, idx=0, direction="home", boarded=True)
        self.assertEqual(
            self.call("s", "state", direction="home")["user"]["stop"], "Perumbakkam"
        )
        with self.assertRaises(ride.Problem):
            self.call("s", "pickup", status="waiting", direction="home")

    def test_holiday_and_special_timetable(self):
        day = ride.DAY(ride.now())
        self.call("s", "pickup", status="waiting")
        self.call("a", "admin-calendar", label="Holiday", day=day, closed=True)
        self.assertEqual(self.call("s", "state")["hold"]["status"], "cancelled")
        for key, action, p in [
            ("d", "start", dict(bus="12", routes=["04"])),
            ("f", "pickup", dict(status="waiting")),
        ]:
            with self.assertRaises(ride.Problem):
                self.call(key, action, **p)
        self.call(
            "a",
            "admin-calendar",
            label="Examination",
            day=day,
            college="06:00",
            reporting="07:00",
            home="12:15",
        )
        d = self.call("d", "start", bus="12", routes=["04"])
        self.assertEqual(d["trip"]["slot"], "06:00")
        self.assertEqual(self.call("f", "state")["slots"]["home"], "12:15")

    def test_late_entry_requires_boarding_and_approval(self):
        import datetime as dt

        day = ride.DAY(ride.now() - 86400)
        stamp = (
            dt.datetime.fromisoformat(day + "T08:18:00")
            .replace(tzinfo=ride.IST)
            .timestamp()
        )
        with patch.object(ride, "now", return_value=int(stamp)):
            self.call(
                "a",
                "admin-calendar",
                label="Regular",
                day="default",
                college="07:00",
                reporting="08:00",
                home="16:15",
            )
            self.call("s", "pickup", status="waiting")
            self.call("d", "start", bus="12", routes=["04"])
            for idx in range(5):
                self.call("d", "arrive", trip=1, idx=idx)
                if idx < 4:
                    self.call("d", "depart", trip=1, idx=idx, boarded=True)
            self.assertFalse(self.call("s", "state")["late"]["verified"])
            self.assertIsNone(self.call("f", "state")["late"])
            self.call("a", "admin-late", trip=1, confirmed=True, reason="Road closure")
            self.assertTrue(self.call("s", "ride-pass")["late"]["verified"])
            report = self.call("a", "admin-analytics", month=day[:7])
            self.assertEqual(report["totals"], dict(trips=1, measured=1, late=1))
            self.assertEqual(report["routes"][0]["boarded"], 1)

            self.assertEqual(report["performance"]["onTimePct"], 0)
            self.assertEqual(report["delays"][0]["delayed"], 1)
            self.assertIsNone(report["daily"][0]["utilisation"])

    def test_scheduled_direction_and_manual_choice(self):
        import datetime as dt

        day = ride.DAY(ride.now() - 86400)
        def at(hour):
            local = dt.datetime.fromisoformat(day + f"T{hour:02}:00:00")
            return patch.object(ride, "now", return_value=int(local.replace(tzinfo=ride.IST).timestamp()))

        with at(7):
            self.call("a", "admin-calendar", label="Exam", day=day, college="06:00",
                      reporting="07:30", home="12:00")
            self.assertEqual(self.call("d", "state", autoDirection=True)["direction"], "college")
        with at(10):
            self.assertEqual(self.call("f", "state", autoDirection=True)["direction"], "home")
            self.assertEqual(self.call("s", "state", direction="college")["direction"], "college")
            self.call("a", "admin-calendar", label="Holiday", day=day, closed=True)
            self.assertTrue(self.call("s", "state", autoDirection=True)["service"]["closed"])
            self.assertEqual(self.call()["demand"], [])

    def test_request_progress_and_cancel(self):
        hold = self.call("s", "pickup", status="waiting")["hold"]
        self.assertFalse(hold["driverNotified"])
        self.call("s", "ready", method="manual")
        driver = self.call("d", "start", bus="12", routes=["04"])
        self.assertTrue(self.call("s", "state")["hold"]["driverNotified"])
        self.assertEqual(driver["readyCounts"]["Perumbakkam"], 1)
        self.call("s", "pickup", status="cancelled")
        self.assertFalse(self.call("s", "state")["hold"]["driverNotified"])
        self.assertEqual(self.call("d", "state")["readyCounts"], {})

    def test_historical_pressure_and_demand_floor(self):
        self.call("a","admin-plan",bus="12", route="04", capacity=1, bay="B")
        for weeks in (1, 2):
            with patch.object(ride, "now", return_value=ride.now() - 604800 * weeks):
                self.call("s", "pickup", status="waiting")
                self.call("f", "pickup", status="waiting")
                t = self.call("d","start",bus="12",routes=["04"])["trip"]
                for idx in range(5):
                    self.call("d","arrive",trip=t["id"],idx=idx)
                    if idx < 4:
                        self.call("d","depart",trip=t["id"],idx=idx,boarded=True)
                self.call("d","end",trip=t["id"],idx=4,empty=True)
        forecast = self.call()["demand"][0]
        self.assertEqual((forecast["expected"], forecast["total"], forecast["risk"]), (2, 0, "over"))
        self.assertTrue(forecast["historical"])
        self.call("s", "pickup", status="waiting")
        self.call("d","start",bus="12",routes=["04"])
        live = self.call()["demand"][0]
        self.assertEqual((live["expected"], live["risk"]), (1, "near"))
        self.assertFalse(live["historical"])

    def test_monthly_response_and_overcrowding(self):
        self.call("a","admin-plan",bus="12", route="04", capacity=40, bay="B")
        fixtures.trip()
        self.call("s", "report", kind="Overcrowding", details="Crowded")
        with ride.database() as c:
            c.execute("UPDATE reports SET created=created-60 WHERE id=3")
        self.change(3, 0, "Acknowledge")
        report = self.call("a", "admin-analytics", month=ride.DAY(ride.now())[:7])
        self.assertEqual(report["performance"]["crowding"], 1)
        self.assertEqual(report["performance"]["responded"], 1)
        self.assertGreaterEqual(report["performance"]["responseSeconds"], 60)
        self.assertEqual(report["daily"][0]["utilisation"], 0)
        self.assertEqual(report["delays"][0]["delayed"], 1)

    def test_digital_pass_identity_and_access(self):
        day = ride.DAY(ride.now())
        self.call(
            "a", "admin-pass", uid="22CS1048", department="CSE", batch="III", until=day
        )
        card = self.call("s", "ride-pass", uid="FAC-402")
        self.assertEqual(card["id"], "22CS1048")
        self.assertEqual(card["department"], "CSE")
        self.assertEqual(card["batch"], "III")
        self.assertEqual(card["status"], "Active")
        self.assertIsNone(card["bus"])
        self.assertTrue({"matrix", "expires", "code"}.isdisjoint(card))
        self.assertEqual(self.call("f", "ride-pass", uid="22CS1048")["id"], "FAC-402")
        for token in ("d", "a"):
            with self.assertRaises(ride.Problem):
                self.call(token, "ride-pass")
        for token in ("f", "a"):
            with self.assertRaises(ride.Problem):
                self.call(token, "check-pass", code="ABC123")
        self.call("d", "start", routes=["04"], bus="12")
        self.assertEqual(self.call("s", "ride-pass")["bus"], "12")
        self.assertIsNone(self.call("s", "ride-pass", direction="home")["bus"])

    def test_portrait_is_private_and_survives_renewal(self):
        from io import BytesIO
        from PIL import Image

        sample = BytesIO()
        Image.new("RGB", (60, 80), "green").save(sample, "PNG")
        fields = dict(uid="22CS1048", department="CSE", batch="III")
        self.call(
            "a",
            "admin-pass",
            **fields,
            until="2000-01-01",
            photo=base64.b64encode(sample.getvalue()).decode(),
        )
        self.call("a", "admin-pass", **fields, until=ride.DAY(ride.now()))
        portrait = self.call("s", "ride-pass")["photo"]
        self.assertEqual(Image.open(BytesIO(base64.b64decode(portrait))).size, (60, 80))
        self.assertNotIn("photo", self.call("s", "state")["pass"])
        self.assertIsNone(self.call("f", "ride-pass", uid="22CS1048")["photo"])

    def test_pass_suspension_expiry_and_renewal(self):
        fields = dict(uid="22CS1048", department="CSE", batch="III")
        with self.assertRaises(ride.Problem):
            self.call("f", "admin-pass-status", uid="22CS1048", suspend=True)
        self.call("a", "admin-pass-status", uid="22CS1048", suspend=True)
        self.assertEqual(self.call("s", "state")["pass"]["status"], "Suspended")
        self.assertFalse(self.call("s", "ride-pass")["eligible"])
        self.assertEqual(self.call("f", "ride-pass")["status"], "Active")
        self.call("a", "admin-pass", **fields, until="2000-01-01")
        self.assertEqual(self.call("s", "ride-pass")["status"], "Suspended")
        self.call("a", "admin-pass-status", uid="22CS1048", suspend=False)
        self.assertEqual(self.call("s", "ride-pass")["status"], "Expired")
        self.call("a", "admin-pass", **fields, until=ride.DAY(ride.now()))
        self.assertTrue(self.call("s", "ride-pass")["eligible"])

    def test_planning_capacity_and_private_progress(self):
        for bus, route in [("12", "04"), ("08", "")]:
            self.call(
                "a",
                "admin-plan",
                route=route,
                bus=bus,
                capacity=1,
                bay="Bay B",
                lat=12.86,
                lon=80.21,
            )
        self.assertEqual(self.call("s", "state")["parking"]["bay"], "Bay B")
        fixtures.trip()
        self.assertEqual(self.call()["demand"][0]["spare"], "08")
        self.change(3, 0, "Acknowledge")
        self.change(3, 1, "Internal note", text="Private detail")
        self.change(3, 2, "Dispatch", bus="08", driver="9000000008", minutes=11)
        details = self.call("s", "state")["incidents"][0]
        self.assertEqual(details["minutes"], 11)
        self.assertEqual(
            [r["action"] for r in details["progress"]], ["Acknowledge", "Dispatch"]
        )
        self.assertNotIn("Private detail", str(details))

    def test_push_only_after_commit(self):
        from shared import push
        import os

        sub = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/1234567890",
            "keys": {"auth": "A" * 22, "p256dh": "B" * 87},
        }
        with patch.dict(
            os.environ,
            RIDE_VAPID_PUBLIC="pub",
            RIDE_VAPID_PRIVATE="priv",
            RIDE_VAPID_SUBJECT="mailto:owner@example.org",
        ), patch.object(push, "deliver") as delivery:
            self.call("s", "subscribe", subscription=sub)
            with self.assertRaises(
                ride.Problem
            ), push.after_save(), ride.database() as c:
                ride.note(c, "22CS1048", "Discarded", "alarm")
                raise ride.Problem("Rolled back")
            delivery.assert_not_called()
            with push.after_save(), ride.database() as c:
                ride.note(c, "22CS1048", "Approaching", "alarm")
                delivery.assert_not_called()
            delivery.assert_called_once()
            self.call("s", "logout")
            with push.after_save(), ride.database() as c:
                ride.note(c, "22CS1048", "No session", "alarm")
            delivery.assert_called_once()
