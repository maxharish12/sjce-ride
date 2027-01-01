"""Transport office permissions, live overview and audited actions."""

import base64, hmac, re
from shared import security
from student_teacher_driver import ride, stop_changes
from student_teacher_driver.ride import one, require, note, by_id

ACCESS = {
    "Super Administrator": ("fleet", "queries", "emergency", "delays", "accounts"),
    "Transport Manager": ("fleet", "queries", "emergency", "delays"),
    "Emergency Coordinator": ("fleet", "emergency", "delays"),
    "Support Staff": ("queries",),
}


def totp(secret, step):
    mac = hmac.digest(base64.b32decode(secret), step.to_bytes(8, "big"), "sha1")
    offset = mac[-1] & 15
    value = int.from_bytes(mac[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{value%1000000:06d}"


def verify(c, user, p):
    a = one(c, "SELECT * FROM administrators WHERE uid=?", user["id"])
    error = "Check your college email and authenticator code."
    email = p.get("email")
    # The single office form omits scope. Never grant privileges from client input.
    require(
        a
        and a["scope"] == p.get("scope", "Super Administrator")
        and (not ride.db.provisioned_production() or a["scope"] == "Super Administrator")
        and isinstance(email, str)
        and user["email"] == email.strip().lower(),
        error,
        401,
    )
    require(a["secret"], error, 401)
    step = ride.now() // 30
    code = p.get("code", "")
    require(isinstance(code, str) and re.fullmatch("[0-9]{6}", code), error, 401)
    match = next(
        (
            s
            for s in (step, step - 1, step + 1)
            if hmac.compare_digest(totp(a["secret"], s), code)
        ),
        None,
    )
    require(
        match is not None
        and c.execute(
            "UPDATE administrators SET last_code=? WHERE uid=? AND last_code<?",
            (match, a["uid"], match),
        ).rowcount,
        error,
        401,
    )


CASES = """SELECT r.*,u.name,u.role,u.route,u.stop,COALESCE(s.bus,t.bus) bus,
 COALESCE(s.status,'New') status,COALESCE(s.revision,0) revision,
 COALESCE(s.urgent,0) urgent,s.minutes,s.replacement,s.backup,
 s.verified_by,s.verified_at,x.base_route,x.base_stop,x.new_route,x.new_stop,x.start_day,x.end_day,x.decision,
 CASE WHEN u.role!='driver' THEN 'queries' WHEN r.kind='Delay' THEN 'delays' ELSE 'emergency' END AS area
 FROM reports r JOIN users u ON r.uid=u.id
 LEFT JOIN stop_changes x ON x.report=r.id
 LEFT JOIN trips t ON t.id=r.trip LEFT JOIN case_state s ON s.report=r.id"""


def rows(c, sql, *args):
    return [dict(r) for r in c.execute(sql, args)]


def state(c, u, scope):
    net = ride.network(c)
    access = ACCESS[scope]
    stamp = ride.now()
    day = ride.DAY(stamp)
    data = dict(
        now=stamp, day=day, user={"name": u["name"], "scope": scope}, access=access
    )
    allowed = [s for s in access if s in ("queries", "emergency", "delays")]
    data["cases"] = rows(
        c,
        "SELECT * FROM ("
        + CASES
        + ") AS cases WHERE area IN ("
        + ",".join("?" for _ in allowed)
        + ") ORDER BY id DESC",
        *allowed,
    )
    visible = {r["id"]: r for r in data["cases"]}
    for r in visible.values():
        if r["decision"]:
            r["reason"] = stop_changes.request_reason(r)
        r["urgent"] = bool(
            r["urgent"] or r["kind"] in ("Accident", "Medical emergency", "Safety")
        )
        if "fleet" not in access:
            r.pop("lat", None)
            r.pop("lon", None)
        r["log"] = []
    for item in c.execute(
        """SELECT l.report,l.created,l.action,l.details,u.name FROM office_log l
    JOIN users u ON u.id=l.admin WHERE l.report IS NOT NULL ORDER BY l.id DESC"""
    ):
        if item["report"] in visible:
            visible[item["report"]]["log"].append(dict(item))
    if "accounts" in access:
        data["pending"] = rows(
            c,
            "SELECT id,name,email,role FROM users WHERE active=0 AND role IN ('teacher','driver')",
        )
        data["activity"] = rows(
            c,
            "SELECT l.created,l.action,l.details,u.name FROM office_log l JOIN users u ON u.id=l.admin WHERE l.report IS NULL ORDER BY l.id DESC LIMIT 8",
        )
        data["security"] = rows(
            c,
            "SELECT created,severity,event,actor,ip,target,details FROM security_log ORDER BY id DESC LIMIT 40",
        )
        data["locked"] = rows(
            c,
            "SELECT key,count,locked_until,updated FROM auth_attempts WHERE locked_until>? ORDER BY locked_until DESC",
            stamp,
        )
        data["sessions"] = rows(
            c,
            """SELECT s.rowid AS id, s.uid, u.name, u.role, s.created, s.expires, s.ip, s.device
               FROM sessions s JOIN users u ON u.id=s.uid
               WHERE s.expires>? ORDER BY COALESCE(s.created,0) DESC, s.rowid DESC LIMIT 50""",
            stamp,
        )
    if "fleet" in access:
        trips = rows(
            c,
            "SELECT t.*,u.name FROM trips t JOIN users u ON t.driver=u.id WHERE t.ended IS NULL ORDER BY t.bus",
        )
        for t in trips:
            ride.info(t)
            ride.expire(c, t)
            t["routes"] = [
                x[0]
                for x in c.execute("SELECT route FROM claims WHERE trip=?", (t["id"],))
            ]
            t["fresh"] = ride.fresh_gps(t, stamp)
            t["fixAt"] = min(t["gps"], t.get("gps_ts") or t["gps"]) if t["gps"] else None
            t["eta"] = ride.estimates(c, t)
            t["riders"] = len(ride.audience(c, t))
        data.update(
            trips=trips,
            tiles=ride.street_tiles_enabled(),
            buses=net["buses"],
            points=net["stops"],
            slots=net["slots"],
            routes=net["routes"],
            holds=rows(
                c,
                """SELECT h.direction,h.route,h.stop,h.trip,h.status,u.role,count(*) total FROM holds h
            JOIN users u ON u.id=h.uid WHERE h.day=? AND h.status IN ('waiting','boarded','expired')
            GROUP BY h.direction,h.route,h.stop,h.trip,h.status,u.role""",
                day,
            ),
            available=rows(
                c,
                """SELECT id,name,buses FROM users WHERE role='driver' AND active=1 AND
          id NOT IN (SELECT driver FROM trips WHERE ended IS NULL) AND id NOT IN
          (SELECT backup FROM case_state WHERE status='Dispatched')""",
            ),
            trends=rows(
                c,
                """SELECT a.route,count(*) total FROM reports r JOIN claims a ON a.trip=r.trip
          WHERE r.kind='Delay' AND r.created>=? GROUP BY a.route ORDER BY total DESC""",
                stamp - 30 * 86400,
            ),
        )
    if scope in ("Super Administrator", "Transport Manager"):
        from student_teacher_driver import campus

        campus.office_view(c, data)
    return data


def log(c, u, action, details, report=None):
    safe_details = security.redact(str(details or ""))
    c.execute(
        "INSERT INTO office_log(created,admin,report,action,details) VALUES(?,?,?,?,?)",
        (ride.now(), u["id"], report, action, safe_details),
    )


def message(p):
    text = security.clean_text(p.get("text"), 1, 800)
    require(text is not None, "Write a message of up to 800 characters.")
    return text


def broadcast(c, t, text):
    require(t and not t["ended"], "An active trip is required.", 409)
    for rider in ride.audience(c, t):
        note(c, rider["id"], f"Transport office · Bus {t['bus']} · {text}", "incident")


def account(c, u, p):
    ROUTES = ride.network(c)["routes"]
    a = one(
        c,
        "SELECT * FROM users WHERE id=? AND active=0 AND role IN ('teacher','driver')",
        p["uid"],
    )
    require(a, "Application already reviewed.", 409)
    if p["op"] == "Reject":
        c.execute("UPDATE users SET active=-1 WHERE id=?", (a["id"],))
    else:
        require(p["op"] == "Approve", "Unknown approval action.")
        route = stop = None
        buses = ""
        if a["role"] == "driver":
            buses = p["bus"]
            require(buses in ride.network(c)["buses"], "Choose an authorised bus.")
        else:
            route, stop = p["route"], p["stop"]
            require(
                route in ROUTES and stop in ROUTES[route][:-1], "Choose a valid stop."
            )
        c.execute(
            "UPDATE users SET active=1,buses=?,route=?,stop=? WHERE id=?",
            (buses, route, stop, a["id"]),
        )
        note(c, a["id"], "Your transport account has been approved.")
    log(c, u, p["op"], a["role"] + " · " + a["id"])


def dispatch(c, r, t, p):
    bus, driver = p["bus"], p["driver"]
    backup = one(
        c, "SELECT * FROM users WHERE role='driver' AND active=1 AND id=?", driver
    )
    require(
        t
        and t["phase"] in ("moving", "waiting")
        and backup
        and bus in ride.network(c)["buses"]
        and bus in backup["buses"].split(","),
        "Choose an authorised driver and bus for a live trip.",
    )
    require(
        not one(
            c,
            "SELECT id FROM trips WHERE ended IS NULL AND (bus=? OR driver=?)",
            bus,
            driver,
        )
        and not one(
            c,
            "SELECT s.report FROM case_state s JOIN reports r ON s.report=r.id WHERE s.status='Dispatched' AND (s.replacement=? OR s.backup=? OR r.trip=?)",
            bus,
            driver,
            t["id"],
        ),
        "Replacement or trip is already assigned.",
        409,
    )
    c.execute(
        "UPDATE case_state SET backup=?,replacement=? WHERE report=?",
        (driver, bus, r["id"]),
    )
    note(
        c,
        driver,
        f"Replacement requested · Bus {bus} for Bus {t['bus']} near {t['path'][t['idx']]}. Contact the office to coordinate the handover.",
        "incident",
    )
    return f"Bus {bus} · {backup['name']}"


def change(c, u, p, access):
    ROUTES = ride.network(c)["routes"]
    rid = p["id"]
    ride.db.lock_update(c, f"report:{rid}")
    r = one(c, CASES + " WHERE r.id=?", rid)
    require(r and r["area"] in access, "No access to that report.", 403)
    require(
        r["revision"] == p["revision"] and r["status"] != "Resolved",
        "Report changed. Refresh to review.",
        409,
    )
    c.execute(
        "INSERT INTO case_state(report,bus) VALUES(?,?) ON CONFLICT DO NOTHING",
        (rid, r["bus"]),
    )
    t = by_id(c, r["trip"])
    op = p["op"]
    current = status = r["status"]
    text = ""
    if op in ("Reply", "Internal note", "Notify riders"):
        text = message(p)
        if op == "Notify riders":
            require(r["area"] != "queries", "Use a private reply for tickets.", 403)
            broadcast(c, t, text)
        elif op == "Reply" and current == "New":
            status = "In progress" if r["area"] == "queries" else "Acknowledged"
    elif op == "Escalate":
        c.execute("UPDATE case_state SET urgent=1 WHERE report=?", (rid,))
    elif op == "Update delay" and r["area"] == "delays":
        minutes = p["minutes"]
        require(
            type(minutes) == int and 1 <= minutes <= 720,
            "Enter a delay between 1 and 720 minutes.",
        )
        c.execute("UPDATE case_state SET minutes=? WHERE report=?", (minutes, rid))
        text = f"{minutes} min"
        status = "Acknowledged"
    elif op == "Acknowledge" and current == "New":
        status = "In progress" if r["area"] == "queries" else "Acknowledged"
    elif op == "Verify" and r["area"] == "emergency" and not r["verified_at"]:
        text = (
            message(p) if p.get("text", "").strip() else "Emergency details verified."
        )
        c.execute(
            "UPDATE case_state SET verified_by=?,verified_at=?,urgent=1 WHERE report=?",
            (u["id"], ride.now(), rid),
        )
        if current == "New":
            status = "Acknowledged"
        security.audit(
            c,
            "emergency_verified",
            actor=u["id"],
            target=f"report:{rid}",
            severity="info",
        )
    elif (
        op == "Dispatch"
        and r["area"] == "emergency"
        and current in ("Acknowledged", "Assistance")
    ):
        minutes = p.get("minutes") or None
        require(
            minutes is None or (type(minutes) == int and 1 <= minutes <= 720),
            "Check the replacement ETA.",
        )
        text = dispatch(c, r, t, p)
        c.execute("UPDATE case_state SET minutes=? WHERE report=?", (minutes, rid))
        status = "Dispatched"
    elif op == "Assistance" and r["area"] == "emergency" and current == "Acknowledged":
        status = "Assistance"
        text = message(p)
    elif op == "Transfer" and current == "Dispatched":
        require(
            t and t["phase"] in ("moving", "waiting") and p.get("confirmed") is True,
            "Confirm the physical handover first.",
        )
        require(
            one(
                c,
                "SELECT id FROM users WHERE id=? AND active=1 AND role='driver'",
                r["backup"],
            ),
            "The replacement driver is no longer available.",
            409,
        )
        c.execute(
            """UPDATE trips SET bus=?,driver=?,lat=NULL,lon=NULL,gps=NULL,gps_ts=NULL,accuracy=NULL,
        capacity='Not reported',updated=? WHERE id=?""",
            (r["replacement"], r["backup"], ride.now(), t["id"]),
        )
        text = f"Service transferred to Bus {r['replacement']}."
        broadcast(c, t, text)
        note(c, r["backup"], text + " Continue the active trip.", "incident")
        status = "Transferred"
    elif op == "Approve stop" and r["kind"] == "Stop change":
        require(
            "accounts" in access,
            "Only super administrators can change assignments.",
            403,
        )
        if r["decision"]:
            text = stop_changes.approve(c, r, p, ROUTES)
        else:
            # Older tickets had no date range and used permanent reassignment.
            route, stop = p["route"], p["stop"]
            require(
                route in ROUTES
                and stop in ROUTES[route][:-1]
                and p.get("confirmed") is True,
                "Check the new stop and confirm approval.",
            )
            require(
                (route, stop) != (r["route"], r["stop"]),
                "Choose a different pickup assignment.",
            )
            require(
                (r["route"], r["stop"]) == (p["fromRoute"], p["fromStop"]),
                "The current assignment has changed. Refresh.",
                409,
            )
            ride.db.lock_update(c, "assignment:" + r["uid"])
            require(
                not one(
                    c,
                    "SELECT report FROM stop_changes WHERE uid=? AND end_day>=? AND decision!='Declined'",
                    r["uid"],
                    ride.DAY(ride.now()),
                ),
                "A temporary assignment is pending or active.",
                409,
            )
            stop_changes.require_idle(c, r["uid"], r["route"], route)
            c.execute(
                "UPDATE users SET route=?,stop=? WHERE id=?", (route, stop, r["uid"])
            )
            text = f"Pickup changed from Route {r['route']} · {r['stop']} to Route {route} · {stop}."
        status = "Resolved"
    elif op == "Resolve":
        text = message(p)
        if r["decision"]:
            require(
                "accounts" in access,
                "Only super administrators can decline stop changes.",
                403,
            )
            c.execute(
                "UPDATE stop_changes SET decision='Declined' WHERE report=?", (rid,)
            )
            text = "Stop change declined · " + text
        if r["area"] == "emergency":
            require(
                p.get("confirmed") is True,
                "Confirm passenger safety before resolution.",
            )
        if current == "Dispatched":
            note(
                c,
                r["backup"],
                f"Incident #{rid} closed. Replacement assignment cancelled.",
                "incident",
            )
        status = "Resolved"
    else:
        raise ride.Problem("Invalid report action.")
    if op not in ("Internal note", "Notify riders", "Escalate"):
        note(
            c,
            r["uid"],
            f"Transport office · #{rid} · {status}" + (" · " + text if text else ""),
            "incident",
        )
    c.execute(
        "UPDATE case_state SET status=?,revision=revision+1 WHERE report=?",
        (status, rid),
    )
    if (
        t
        and not t["ended"]
        and r["area"] == "emergency"
        and status != current
        and status != "Transferred"
    ):
        broadcast(c, t, f"Bus {t['bus']} · {r['kind']} · {status}")
    log(c, u, op, text, rid)


def operate(c, u, action, p):
    a = one(c, "SELECT * FROM administrators WHERE uid=?", u["id"])
    require(
        a and a["scope"] in ACCESS and a["secret"],
        "Office access required.",
        403,
    )
    if ride.db.provisioned_production():
        require(a["scope"] == "Super Administrator", "Office access required.", 403)
        # Applies only to the authenticated request, including on pooled connections.
        c.execute("SET LOCAL sjce.office = 'verified'")
    access = ACCESS[a["scope"]]
    from student_teacher_driver import campus

    if action in (
        "admin-calendar",
        "admin-plan",
        "admin-pass",
        "admin-late",
        "admin-analytics",
        "admin-pass-status",
    ):
        require(
            a["scope"] in ("Super Administrator", "Transport Manager"),
            "Transport manager required.",
            403,
        )
        if action == "admin-analytics":
            return campus.analytics(c, p.get("month"))
        if action in ("admin-pass", "admin-pass-status"):
            require("accounts" in access, "Super administrator required.", 403)
        campus.manage(c, u, action, p)
        return state(c, u, a["scope"])
    if (
        action
        in ("admin-route", "admin-bus", "admin-enrol", "admin-disable", "admin-reissue")
        and "accounts" in access
    ):
        from admin_portal import office

        result = office.manage(c, u, action, p)
        data = state(c, u, a["scope"])
        if result:
            data["activation"] = result
        return data
    elif action == "admin-case":
        change(c, u, p, access)
    elif action == "admin-account" and "accounts" in access:
        account(c, u, p)
    elif action == "admin-announce" and "fleet" in access:
        t = by_id(c, p["trip"])
        text = message(p)
        broadcast(c, t, text)
        note(c, t["driver"], "Transport office · " + text, "incident")
        log(c, u, "Announcement", f"Bus {t['bus']} · {text}")
    elif action == "admin-revoke-session":
        require("accounts" in access, "Not available for your role.", 403)
        sid = p.get("id")
        require(type(sid) == int and sid > 0, "Invalid session reference.")
        target = one(c, "SELECT uid FROM sessions WHERE rowid=?", sid)
        require(target, "Session not found.", 404)
        c.execute("DELETE FROM sessions WHERE rowid=?", (sid,))
        security.audit(
            c,
            "admin_revoked_session",
            actor=u["id"],
            target=target["uid"],
            severity="warn",
            details=f"session={sid}",
        )
        log(c, u, "Revoke session", f"{target['uid']} · #{sid}")
    elif action == "admin-unlock":
        require("accounts" in access, "Not available for your role.", 403)
        key = security.clean_text(p.get("key"), 3, 120, allow_newlines=False)
        require(key is not None, "Invalid lockout key.")
        c.execute("DELETE FROM auth_attempts WHERE key=?", (key,))
        security.audit(
            c, "account_unlocked", actor=u["id"], target=key, severity="warn"
        )
        log(c, u, "Unlock account", key)
    elif action == "admin-security":
        if "accounts" not in access:
            security.audit(
                c,
                "unauthorized_security_log",
                actor=u["id"],
                target=action,
                severity="high",
                details=a["scope"],
            )
            raise ride.Problem("Not available for your role.", 403)
    else:
        if action != "admin-state":
            security.audit(
                c,
                "unauthorized_admin_action",
                actor=u["id"],
                target=action,
                severity="warn",
                details=a["scope"],
            )
            raise ride.Problem("Not available for your role.", 403)
    return state(c, u, a["scope"])
