"""Optional Chromium smoke test against an isolated local application and synthetic data."""

import os, tempfile, threading, shutil
from pathlib import Path
from playwright.sync_api import sync_playwright
from tests import fixtures
import server
from student_teacher_driver import ride
from admin_portal import admin

os.environ.update(RIDE_TILES="0", RIDE_DEBUG="1")
folder = tempfile.TemporaryDirectory()
ride.DB = Path(folder.name) / "pilot.sqlite"
fixtures.seed()
with ride.database() as c:
    secret = ride.one(
        c, "SELECT secret FROM administrators WHERE uid=?", fixtures.DEMO_ID
    )["secret"]
    c.execute(
        "INSERT INTO bus_plans VALUES('12','04',34,'Zone B · Bay 07',12.8698,80.2196)"
    )
    c.execute(
        "INSERT INTO service_days VALUES('default','Regular service','07:20','16:30','08:00',0)"
    )
    c.execute(
        "INSERT INTO pass_profiles(uid,department,batch,valid_until) VALUES('22CS1048','CSE','III','2035-06-30')"
    )
with server.make_server(
    "127.0.0.1", 0, server.app, server_class=server.Server, handler_class=server.Quiet
) as httpd, sync_playwright() as pw:
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:" + str(httpd.server_port)
    b = pw.chromium.launch(
        executable_path=os.getenv("RIDE_TEST_CHROMIUM") or shutil.which("chromium"),
    )
    errors = []

    def tab(role, uid, width=390):
        p = b.new_page(viewport={"width": width, "height": 844}, locale="en-IN")
        p.set_default_timeout(5500)
        p.route("https://**", lambda r: r.abort())
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("dialog", lambda d: d.dismiss())
        p.goto(base + ("/admin" if role == "admin" else "/"))
        p.locator("body:not(.loading)").wait_for()
        if role == "admin":
            assert p.locator('#scopes, [name="scope"], [type="radio"]').count() == 0
            assert p.locator("#credentials input").count() == 4
            for k, v in {
                "email": "transport.admin@example.test",
                "code": admin.totp(secret, ride.now() // 30),
                "id": uid,
                "password": "RideDemo!26",
            }.items():
                p.locator(f"[name={k}]").fill(v)
            p.locator('[name=password]').fill("wrong")
            p.locator("#credentials [type=submit]").click()
            p.locator("#login-error", has_text="4 attempts left").wait_for()
            p.locator('[name=password]').fill("RideDemo!26")
            p.locator('[name=code]').fill(admin.totp(secret, ride.now() // 30))
            p.locator("#credentials [type=submit]").click()
            p.locator(".campus-actions").wait_for()
        else:
            p.locator("#welcome").wait_for()
            assert not p.locator("#tab-student").is_visible()
            if role == "student":
                snap(p, "welcome")
                p.locator('[name=welcome-language][value=ta]').check()
                snap(p, "welcome-ta")
                assert "GPS இல்லாமல்" in p.locator("#skip-location").inner_text()
                p.locator("#skip-location").click()
                p.locator("#ride-preferences").wait_for()
                assert "மாணவர்" in p.locator("#tab-student").inner_text()
                p.reload()
                p.locator("#ride-preferences").wait_for()
                assert p.locator("#welcome").is_hidden()
                p.locator("#ride-preferences").click()
                p.locator('[name=welcome-language][value=en]').check()
                # Skipping takes precedence over a late permission response.
                p.evaluate("navigator.geolocation.getCurrentPosition = ok => window.lateGPS = ok")
                p.locator("#enable-location").click()
                p.locator("#skip-location").click()
                p.evaluate("window.lateGPS()")
                assert "Student" in p.locator("#tab-student").inner_text()
                assert p.evaluate("localStorage.locate") == "0"
            elif role == "teacher":
                p.context.grant_permissions(["geolocation"])
                p.context.set_geolocation({"latitude": 12.9, "longitude": 80.2})
                p.locator("#enable-location").click()
                p.locator("#ride-preferences").wait_for()
                assert p.evaluate("localStorage.locate") == "1"
            else:
                p.context.grant_permissions([])
                p.locator("#enable-location").click()
                p.locator("#ride-preferences").wait_for()
                assert p.evaluate("localStorage.locate") == "0"
            p.locator("#tab-" + role).click()
            registration = p.locator("#signup-link")
            assert registration.is_visible()
            assert registration.get_attribute("href") == "/views/register.html?role=" + role
            f = p.locator("#panel-" + role + " form")
            f.locator("input").nth(0).fill(uid)
            f.locator("input").nth(1).fill("wrong")
            f.locator("input").nth(1).press("Enter")
            feedback = f.locator('[role="alert"]', has_text="4 attempts left")
            feedback.wait_for()
            assert feedback.bounding_box()["y"] < f.locator("[type=submit]").bounding_box()["y"]
            f.locator("input").nth(1).fill("RideDemo!26")
            assert feedback.is_visible()
            f.locator("input").nth(1).press("Enter")
            p.wait_for_url("**/views/*.html")
            p.locator("body:not(.loading)").wait_for()
        return p

    def snap(p, name):
        print(
            name,
            p.url,
            p.evaluate("document.body.scrollWidth-window.innerWidth"),
            errors,
            flush=True,
        )
        assert p.evaluate("document.body.scrollWidth <= window.innerWidth"), name
        if os.getenv("RIDE_TEST_SHOTS"):
            p.screenshot(
                path=os.path.join(
                    os.environ["RIDE_TEST_SHOTS"], "ride-" + name + ".png"
                ),
                full_page=True,
            )

    def check_timetable(page, role):
        admin_view = role == "admin"
        button = page.get_by_role("link", name="Bus routes", exact=True)
        button.wait_for()
        if not admin_view:
            assert button.bounding_box()["y"] < 100
            assert button.get_attribute("href").endswith("?route=04")
        button.click()
        page.locator('#services [data-route="E43"]').wait_for(state="attached")
        assert page.locator("#services button").count() == 62
        if not admin_view:
            # Synthetic route 04 is outside the published directory.
            assert page.locator("#summary-panel").is_hidden()
        page.locator("#filter").fill("E43")
        page.locator("#badge").get_by_text("E43", exact=True).wait_for()
        assert "Chengalpet" in page.locator("#origin").inner_text()
        assert "5:45 AM" in page.locator("#stops").inner_text()
        assert page.locator("#stops li").count() == 10
        if role == "student":
            page.goto(base + "/views/timetable.html?route=E43")
            page.locator('#services [data-route="E43"][aria-pressed=true]').wait_for()
            assert page.locator("#filter").input_value() == ""
        page.locator("#map.leaflet-container").wait_for()
        snap(page, role + "-routes")
        page.locator("#filter").fill("")
        if page.viewport_size["width"] < 750:
            page.get_by_role("button", name="Show all").click()
            page.locator('#services.expanded [data-route="E52"]').click()
            page.get_by_text("Only the starting point", exact=False).wait_for()
            assert page.locator("#preview").is_hidden()
        page.locator("#access").click()
        if admin_view:
            page.locator(".campus-actions").wait_for()
        else:
            page.locator("#bus-routes").wait_for()

    def check_startup():
        page = b.new_page(viewport={"width": 375, "height": 760})
        page.set_default_timeout(6500)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("https://**", lambda r: r.abort())
        page.add_init_script("""
            AbortSignal.timeout = undefined;
            String.prototype.replaceAll = undefined;
            sessionStorage.routes = 'invalid';
            Object.defineProperty(window, 'localStorage', {
                get: () => { throw Error('Storage blocked'); }
            });
        """)
        page.route("**/api/config", lambda r: r.fulfill(status=503, json={"error": "Unavailable"}))
        page.goto(base + "/")
        page.locator("#skip-location").click()
        for role in ("teacher", "driver", "student"):
            page.locator("#tab-" + role).click()
            page.locator("#panel-" + role + " form").wait_for()
        assert page.evaluate("sessionStorage.routes") is None
        assert page.locator("#signup-link").is_visible()
        page.route("**/api/login", lambda r: r.fulfill(content_type="text/html", body="Unavailable"))
        form = page.locator("#panel-student form")
        form.locator("input").first.fill("fixture")
        form.locator("input").nth(1).fill("invalid-response-test")
        form.locator("[type=submit]").click()
        page.get_by_text("Server unavailable", exact=False).wait_for()
        assert page.evaluate("sessionStorage.token") is None
        page.evaluate("sessionStorage.token = 'expired-fixture'")
        reads = []

        def state(route):
            reads.append(1)
            route.fulfill(status=503 if len(reads) <= 2 else 401, json={"error": "Unavailable"})

        page.route("**/api/state", state)
        page.goto(base + "/views/home.html")
        retry = page.get_by_role("button", name="Try again")
        retry.wait_for()
        assert len(reads) == 2 and page.evaluate("sessionStorage.token") == "expired-fixture"
        retry.click()
        page.locator("#tab-student").wait_for()
        assert "session expired" in page.locator("#toast").inner_text()
        assert len(reads) == 3 and page.evaluate("sessionStorage.token") is None
        page.close()

    try:
        check_startup()
        p = tab("student", "22CS1048")
        if p.locator("#trip-choice span").inner_text() == "Towards home":
            p.locator("#trip-choice button").click()
            p.get_by_text("Towards college", exact=True).wait_for()
        assert p.locator("#hold-btn").bounding_box()["y"] < 700
        p.get_by_role("button", name="Trip change", exact=True).click()
        p.locator("#stop-request [name=details]").wait_for()
        p.locator("dialog button").first.click()
        snap(p, "home")
        check_timetable(p, "student")
        p.get_by_role("button", name="Reminders", exact=True).first.click()
        snap(p, "reminders")
        p.locator("input[name=walk]").fill("6")
        p.locator("#ride-settings [type=submit], #ride-settings button.dark").click()
        p.locator("dialog").wait_for(state="hidden")
        p.get_by_role("link", name="Bus pass", exact=True).click()
        panel = p.locator("#digital-pass")
        panel.get_by_text("Active", exact=True).wait_for()
        for detail in ("22CS1048", "CSE · III", "12", "Perumbakkam", "2035"):
            assert detail in panel.inner_text()
        clock = panel.locator("time").inner_text()
        assert "IST" in clock
        p.wait_for_function(
            "t => document.querySelector('#digital-pass time').textContent !== t",
            arg=clock,
        )
        assert not panel.locator("canvas, input").count()
        snap(p, "pass")
        p.locator("dialog button").first.click()
        p.get_by_role("button", name="Find bus", exact=True).click()
        p.locator("#bay-map").wait_for()
        snap(p, "parking")
        p.locator("dialog button").first.click()
        p.locator("#trip-choice button").click()
        p.get_by_text("Towards home", exact=True).wait_for()
        p.locator("#hold-btn").click()
        p.get_by_text("Press and hold to board at campus.").wait_for()
        p.locator("#hold-place-btn").press("Enter")
        p.locator("#hold-ready").click()
        p.locator("#manual").click()
        p.get_by_text("Checked in", exact=True).wait_for()
        assert p.locator("#pickup-progress .done").count() == 2
        snap(p, "hold")
        p.get_by_role("link", name="Support", exact=True).click()
        p.get_by_text("How can we help today?").wait_for()
        snap(p, "support")
        p.locator("#request-stop").click()
        p.locator("#stop-request").wait_for()
        p.locator("dialog button").first.click()
        p.locator("#report-issue").click()
        p.locator("dialog textarea").wait_for()
        p.locator("dialog button").first.click()
        p.get_by_role("link", name="Profile", exact=True).click()
        p.locator("#profile-pass").wait_for()
        snap(p, "profile")
        f = tab("teacher", "FAC-402", 360)
        snap(f, "teacher-home")
        check_timetable(f, "teacher")
        f.get_by_role("link", name="Bus pass", exact=True).click()
        f.locator("#digital-pass").get_by_text("FAC-402", exact=False).wait_for()
        assert not f.locator("dialog canvas, dialog input, #verify").count()
        snap(f, "faculty-pass")
        f.locator("dialog button").first.click()
        f.get_by_role("link", name="Profile", exact=True).click()
        for rider in (p, f):
            rider.locator("#profile-pass").wait_for()
            assert rider.locator("#profile-tools").inner_text() == "Reminders"
            assert rider.locator("main").get_by_text("Support").count() == 0
            support = rider.get_by_role("link", name="Support", exact=True)
            assert support.get_attribute("href") == "/views/support.html"
        p.locator("#profile-pass").click()
        panel.get_by_text("Active", exact=True).wait_for()
        f.get_by_role("link", name="Home", exact=True).click()
        change = f.get_by_role("button", name="Change stop", exact=True)
        change.click()
        form = f.locator("#stop-request")
        assert not form.locator("[name=details]").count()
        form.locator("[name=route]").select_option("04")
        form.locator("[name=place]").select_option(label="Tambaram")
        form.locator("[name=endDay]").fill(ride.DAY(ride.now() + 2 * 86400))
        form.locator("[type=submit]").click()
        f.locator("#digital-pass").get_by_text("Tambaram", exact=True).wait_for()
        f.locator("dialog button").first.click()
        change.click()
        form.get_by_text("Request admin approval", exact=True).wait_for()
        form = f.locator("#stop-request")
        place = form.locator("[name=place]")
        assert place.is_disabled()
        form.locator("[name=route]").select_option("04")
        assert "Velachery" not in place.inner_text()
        form.locator("[name=route]").select_option("07")
        place.select_option(label="Velachery")
        assert not form.evaluate("form => form.checkValidity()")
        form.locator("[name=details]").fill("Exam duty near Velachery")
        form.locator("[name=endDay]").fill(ride.DAY(ride.now() + 2 * 86400))
        form.get_by_text("3 days", exact=False).wait_for()
        snap(f, "stop-request")
        form.locator("[type=submit]").click()
        f.get_by_text("Waiting for approval.", exact=False).wait_for()
        f.locator("dialog button").first.click()
        f.get_by_role("link", name="Support", exact=True).click()
        f.get_by_text("Pending approval", exact=False).wait_for()
        f.get_by_role("link", name="Bus pass", exact=True).click()
        f.locator("#digital-pass").get_by_text("Tambaram", exact=True).wait_for()
        assert f.locator(".trip-window").count()
        a = tab("admin", fixtures.DEMO_ID, 1280)
        a.locator('[data-act="inbox"]').click()
        a.locator("dialog [data-act=case]").filter(has_text="Teacher stop update").click()
        a.get_by_text("For information only. No approval needed.", exact=True).wait_for()
        assert not a.get_by_role("button", name="Approve stop change").count()
        a.locator('[data-act="inbox"]').click()
        a.locator("dialog [data-act=case]").filter(has_text="Exam duty").click()
        a.get_by_text("Existing change", exact=True).wait_for()
        a.get_by_role("button", name="Approve stop change").click()
        a.locator("dialog").get_by_text("3 days", exact=True).wait_for()
        assert a.locator("dialog .trip-reason").inner_text() == "Exam duty near Velachery"
        snap(a, "approve-stop")
        a.locator('dialog [name="confirmed"]').check()
        a.get_by_role("button", name="Approve request").click()
        a.locator("dialog").wait_for(state="hidden")
        f.locator("#digital-pass").get_by_text("Velachery", exact=True).wait_for(timeout=10000)
        assert "Temporary trip" in f.locator("#digital-pass").inner_text()
        assert "Exam duty" not in f.locator("#digital-pass").inner_text()
        snap(f, "approved-pass")
        f.locator("dialog button").first.click()
        f.get_by_text("Approved · Active", exact=False).wait_for(timeout=9000)
        f.get_by_role("link", name="Profile", exact=True).click()
        f.get_by_text("Velachery", exact=True).wait_for()
        snap(f, "temporary-stop")
        f.locator("#profile-pass").click()
        f.locator("#digital-pass").get_by_text("Velachery", exact=True).wait_for()
        f.locator("#digital-pass").get_by_text("Temporary trip", exact=True).wait_for()
        f.locator("dialog button").first.click()
        d = tab("driver", "9000000012")
        snap(d, "driver")
        d.locator("#dir-home").click()
        d.get_by_text("1 pickup request", exact=False).wait_for()
        d.locator("#request-list summary").click()
        d.get_by_text("SJCE Campus · 1", exact=False).wait_for()
        d.get_by_text("START TRIP", exact=True).click()
        d.wait_for_url("**/live.html")
        d.locator("body:not(.loading)").wait_for()
        snap(d, "live")
        d.locator("#tools button").last.click()
        assert "1 checked in" in d.locator("dialog").inner_text()
        d.locator("dialog button").first.click()
        a.locator('[data-page="dashboard"]:visible').first.click()
        snap(a, "admin")
        a.get_by_role("link", name="Bus routes & timings").wait_for()
        check_timetable(a, "admin")
        a.get_by_role("button", name="View fleet", exact=True).click()
        a.get_by_role("link", name="04 timetable").click()
        a.get_by_role("link", name="Back to fleet").click()
        a.get_by_role("link", name="04 timetable").wait_for()
        a.locator('[data-page="dashboard"]:visible').first.click()
        for act in ["calendar", "planning", "passes", "late", "analytics"]:
            a.locator('[data-act="' + act + '"]').first.click()
            a.locator("dialog[open]").wait_for()
            snap(a, act)
            a.locator("dialog [data-act=close]").click()
        a.locator("[data-act=calendar]").click()
        a.get_by_role("button", name="Add a date", exact=True).click()
        a.locator("dialog [name=day]").fill("2035-06-16")
        a.locator("dialog [name=label]").fill("College closed")
        a.locator("dialog [name=closed]").check()
        a.locator("dialog [type=submit]").click()
        a.locator("dialog").wait_for(state="hidden")
        a.locator("[data-act=calendar]").click()
        a.get_by_text("College closed", exact=True).wait_for()
        a.locator("dialog [data-act=close]").click()
        a.locator("[data-act=planning]").click()
        a.locator('dialog [data-act=plan][data-key="08"]').click()
        a.locator("dialog [name=capacity]").fill("44")
        a.locator("dialog [type=submit]").click()
        a.locator("dialog").wait_for(state="hidden")
        a.locator("[data-act=analytics]").click()
        with a.expect_download() as dl:
            a.locator("#csv-export").click()
        csv = dl.value.path().read_text()
        for label in ["Current capacity", "On time by reporting time", "Delayed trips",
                      "Mean first office response", "Overcrowding reports", "Utilisation"]:
            assert label in csv
        a.locator("dialog [data-act=close]").click()
        a.set_viewport_size({"width": 365, "height": 790})
        snap(a, "office-phone")
        check_timetable(a, "admin")
        for action, status in [("suspend", "Suspended"), ("resume", "Active")]:
            a.locator('[data-act="passes"]').first.click()
            a.locator(f'dialog [data-key="{action}"]').click()
            a.locator('dialog [name="uid"]').fill("22CS1048")
            a.locator('dialog [name="confirmed"]').check()
            a.locator('dialog [type="submit"]').click()
            a.locator("dialog").wait_for(state="hidden")
            panel.get_by_text(status, exact=True).wait_for(timeout=9000)
            assert p.locator("#profile-status").inner_text() == status + " Pass"
            if action == "suspend":
                snap(p, "suspended")
        p.locator("dialog button").first.click()
        for rider in (p, f):
            rider.get_by_role("link", name="Sign Out", exact=True).click()
            rider.wait_for_url(base + "/")
            rider.locator("#ride-preferences").wait_for()
            assert rider.locator("#welcome").is_hidden()
        p.evaluate("localStorage.lang='ta'")
        p.route("**/api/config", lambda route: route.fulfill(json={"signup": True}))
        p.goto(base + "/views/register.html")
        p.get_by_text("புதிய கணக்கு", exact=True).wait_for()
        snap(p, "register-ta")
        d.locator("#driver-tabs button").last.click()
        d.locator("#driver-language").click()
        d.locator("#driver-tabs button").first.click()
        d.get_by_text("அவசரம்", exact=True).click()
        assert d.locator("dialog select").input_value() == "Breakdown"
        d.locator("dialog select").select_option("Delay")
        assert d.locator("#delay-time").is_visible()
        snap(d, "emergency-ta")
        assert not errors, errors
    except Exception:
        for i, pg in enumerate(b.contexts):
            for t in pg.pages:
                print(t.url, t.locator("body").inner_text()[:420], errors)
        raise
    finally:
        b.close()
        httpd.shutdown()
