"""One origin for the original Stitch screens and JSON API. PostgreSQL dependencies are optional."""

import json, os, sys, sqlite3, secrets, re, ssl, smtplib, threading, time, traceback, mimetypes
from email.message import EmailMessage
from contextlib import closing
from http import HTTPStatus
from socketserver import ThreadingMixIn
from wsgiref.simple_server import make_server, WSGIServer, WSGIRequestHandler
from shared import db, security, push
from student_teacher_driver import ride, enrollment
from student_teacher_driver.ride import (
    ROOT,
    require,
    Problem,
    one,
    database,
    password,
    digest,
    now,
)

RIDE_WEB = ROOT / "student_teacher_driver/frontend"
ADMIN_WEB = ROOT / "admin_portal/frontend"
ASSETS = ROOT / "shared/assets"


def static_file(path):
    """Map the original public URLs to the two portal folders."""
    require(
        isinstance(path, str) and "\x00" not in path and len(path) <= 256,
        "Not found.",
        404,
    )
    # Block source maps, dotfiles, and private source/database extensions.
    lower = path.lower()
    if any(part.startswith(".") for part in path.split("/") if part):
        raise Problem("Not found.", 404)
    if lower.endswith((".map", ".py", ".pyc", ".sql", ".sqlite", ".sqlite3", ".db", ".env", ".toml", ".ini", ".bat", ".sh")):
        raise Problem("Not found.", 404)
    if path in ("/admin", "/admin/", "/views/admin.html"):
        root, name = ADMIN_WEB, "admin.html"
    elif path in ("/admin.js", "/admin.css"):
        root, name = ADMIN_WEB, path[1:]
    elif path.startswith("/assets/"):
        root, name = ASSETS, path.removeprefix("/assets/")
    else:
        root = RIDE_WEB
        name = "views/login.html" if path == "/" else path.lstrip("/")
    target = (root / name).resolve()
    require(target.is_relative_to(root), "Not found.", 404)
    return target


LIMIT = {}
LOCK = threading.Lock()


def throttle(ip, bucket="auth", limit=16, window=60):
    with LOCK:
        LIMIT[ip] = [t for t in LIMIT.get(ip, []) if now() - t < 60]
        require(len(LIMIT[ip]) < 16, "Try again in one minute.", 429)
        LIMIT[ip].append(now())
    require(
        security.LIMITER.allow(bucket, ip, limit, window, now()),
        "Try again in one minute.",
        429,
    )


def mail(to, title, text):
    m = EmailMessage()
    m["From"] = os.environ["SMTP_FROM"]
    m["To"] = to
    m["Subject"] = "SJCE Ride | " + title
    m.set_content(text)
    with smtplib.SMTP_SSL(
        os.environ["SMTP_HOST"],
        int(os.getenv("SMTP_PORT", "465")),
        timeout=8,
        context=ssl.create_default_context(),
    ) as s:
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        s.send_message(m)


def deliver(num):
    with database() as c:
        r = one(
            c,
            "SELECT r.*,t.bus FROM reports r LEFT JOIN trips t ON r.trip=t.id WHERE r.id=?",
            num,
        )
    status = "Received by transport office"
    if os.getenv("VERCEL_ENV") == "preview":
        status = "Saved to the preview office only"
    elif os.getenv("RIDE_OFFICE_EMAIL") and os.getenv("SMTP_HOST"):
        try:
            mail(
                os.environ["RIDE_OFFICE_EMAIL"],
                r["kind"] + " #" + str(num),
                json.dumps(r, indent=2, ensure_ascii=False),
            )
            status = "Accepted by mail server"
        except Exception:
            status = "Received by transport office • email unavailable"
    with database() as c:
        c.execute("UPDATE reports SET delivery=? WHERE id=?", (status, num))
    return {"id": num, "delivery": status}


class LoginFailure(Problem):
    """Keep responses identical for incorrect IDs, passwords and verification codes."""

    def __init__(self, failures, retry_seconds=0, status=401):
        self.retry_seconds = max(0, retry_seconds)
        self.attempts_left = max(0, security.LOCK_MAX_FAILURES - failures)
        if self.retry_seconds:
            minutes = (self.retry_seconds + 59) // 60
            unit = "minute" if minutes == 1 else "minutes"
            message = f"No attempts left. Sign-in locked. Try again in {minutes} {unit}."
        else:
            unit = "attempt" if self.attempts_left == 1 else "attempts"
            message = f"Check your sign-in details. {self.attempts_left} {unit} left."
        super().__init__(message, status)


def error_payload(error):
    result = {"error": str(error)}
    if isinstance(error, LoginFailure):
        result.update(attemptsLeft=error.attempts_left, retryAfterSeconds=error.retry_seconds)
    return result


def auth(action, p, ip="", user_agent=""):
    role = p.get("role")
    require(
        role in ("student", "teacher", "driver")
        or (role == "admin" and action == "login"),
        "Choose a role.",
    )
    if action == "login":
        raw_id = security.clean_text(p.get("id"), 1, 64, allow_newlines=False)
        raw_pw = p.get("password")
        require(
            raw_id is not None and isinstance(raw_pw, str) and 1 <= len(raw_pw) <= 128,
            "Check your role, ID and password.",
            401,
        )
        uid = raw_id.upper()
        lock_key = security.lockout_key(role, uid)
        with database() as c:
            wait = security.lock_seconds_left(c, lock_key, now())
            if wait:
                security.audit(
                    c,
                    "login_locked",
                    actor=uid,
                    ip=ip,
                    severity="high",
                    details=f"role={role}",
                )
            else:
                user = one(c, "SELECT * FROM users WHERE id=? AND role=?", uid, role)
        if wait:
            raise LoginFailure(security.LOCK_MAX_FAILURES, wait, 429)
        hashed = password(raw_pw, user["hash"].split(":")[0] if user else None)
        valid_pw = bool(user and secrets.compare_digest(user["hash"], hashed))
        if not valid_pw:
            with database() as c:
                count, locked_until = security.record_auth_failure(c, lock_key, now())
                security.audit(
                    c,
                    "login_failed",
                    actor=uid,
                    ip=ip,
                    severity="high" if locked_until > now() else "warn",
                    details=f"role={role} failures={count}",
                )
            raise LoginFailure(count, locked_until - now())
        require(user["active"] == 1, "This account is awaiting college approval.", 403)
        token = secrets.token_urlsafe(32)
        auth_error = None
        saved = None
        with database() as c:
            # A concurrent failure may have locked this account during password checking.
            db.lock_update(c, lock_key)
            wait = security.lock_seconds_left(c, lock_key, now())
            if wait:
                raise LoginFailure(security.LOCK_MAX_FAILURES, wait, 429)
            if role == "admin":
                from admin_portal import admin

                try:
                    admin.verify(c, user, p)
                except Problem:
                    count, locked_until = security.record_auth_failure(c, lock_key, now())
                    security.audit(
                        c,
                        "admin_2fa_failed",
                        actor=uid,
                        ip=ip,
                        severity="high",
                        details=f"failures={count}",
                    )
                    auth_error = LoginFailure(count, locked_until - now())
            if auth_error is None:
                if role != "admin" and enrollment.enabled():
                    saved = one(c, "SELECT language FROM signup_roster WHERE uid=? AND registered_at IS NOT NULL", uid)
                security.clear_auth_failures(c, lock_key)
                c.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
                device = security.parse_device(user_agent)
                c.execute(
                    "INSERT INTO sessions(token,uid,expires,created,ip,device) VALUES(?,?,?,?,?,?)",
                    (digest(token), uid, now() + 43200, now(), str(ip or "")[:64], device),
                )
                security.audit(
                    c, "login_success", actor=uid, ip=ip, details=f"role={role} device={device}"
                )
        if auth_error is not None:
            raise auth_error
        result = dict(token=token, role=role)
        if saved:
            result["language"] = saved["language"]
        return result
    email = security.clean_text(p.get("email"), 5, 160, allow_newlines=False)
    domain = os.getenv("RIDE_DOMAIN", "").lower()
    require(
        email is not None
        and role in ("driver", "teacher")
        and re.fullmatch(r"[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]+", email.lower())
        and domain
        and email.lower().endswith("@" + domain),
        "Use a configured college email.",
    )
    email = email.lower()
    if action == "otp":
        require(
            security.LIMITER.allow("otp", ip, 5, 600, now()),
            "Too many verification code requests. Try again later.",
            429,
        )
        code = f"{secrets.randbelow(1000000):06d}"
        with database() as c:
            db.lock_update(c, "otp:" + email)
            old = one(c, "SELECT * FROM codes WHERE email=?", email)
            require(
                not old or old["expires"] < now() + 555,
                "Wait 45 seconds before resending.",
                429,
            )
            c.execute(
                "INSERT INTO codes(email,digest,expires,attempts) VALUES(?,?,?,0) "
                "ON CONFLICT(email) DO UPDATE SET digest=excluded.digest,expires=excluded.expires,attempts=0",
                (email, digest(code), now() + 600),
            )
            security.audit(c, "otp_requested", actor=email, ip=ip, details=f"role={role}")
        try:
            mail(
                email,
                "Verify your account",
                f"Your verification code is {code}. It expires in 10 minutes.",
            )
        except Exception:
            raise Problem("Email delivery unavailable. Check SMTP settings.", 503)
        return {"message": "Verification email submitted."}
    raw_uid = security.clean_text(p.get("id"), 3, 24, allow_newlines=False)
    raw_name = security.clean_text(p.get("name"), 2, 80, allow_newlines=False)
    raw_pw = p.get("password")
    raw_code = p.get("code")
    require(raw_uid is not None, "Enter a valid phone number or teacher ID.")
    uid = raw_uid.upper()
    require(
        re.fullmatch(r"[0-9]{10}" if role == "driver" else r"[A-Z0-9-]{3,24}", uid),
        "Enter a valid phone number or teacher ID.",
    )
    require(
        isinstance(raw_pw, str)
        and 15 <= len(raw_pw) <= 128
        and raw_name is not None
        and isinstance(raw_code, str)
        and re.fullmatch(r"[0-9]{6}", raw_code),
        "Enter your name and a password of at least 15 characters.",
    )
    with database() as c:
        db.lock_update(c, "otp:" + email)
        row = one(
            c,
            "SELECT * FROM codes WHERE email=? AND expires>? AND attempts<5",
            email,
            now(),
        )
        success = row and secrets.compare_digest(row["digest"], digest(raw_code))
        if success:
            c.execute("DELETE FROM codes WHERE email=?", (email,))
        else:
            c.execute("UPDATE codes SET attempts=attempts+1 WHERE email=?", (email,))
            security.audit(c, "otp_invalid", actor=email, ip=ip, severity="warn")
    require(success, "Invalid or expired verification code.")
    try:
        with database() as c:
            c.execute(
                "INSERT INTO users(id,role,name,email,hash,active) VALUES(?,?,?,?,?,0)",
                (uid, role, raw_name, email, password(raw_pw)),
            )
            security.audit(c, "register_submitted", actor=uid, ip=ip, details=f"role={role}")
    except db.INTEGRITY_ERRORS:
        raise Problem("This ID or email is already registered.", 409)
    return {"message": "Application saved. College approval required before sign-in."}


def api(action, p, env):
    require(security.SAFE_ACTION.fullmatch(action or ""), "Not found.", 404)
    ip = env.get("REMOTE_ADDR", "")
    require(
        security.LIMITER.allow("api", ip, 180, 60, now()),
        "Too many requests. Please try again shortly.",
        429,
    )
    registration = os.getenv("VERCEL_ENV") != "preview" and all(
        os.getenv(k)
        for k in ("RIDE_DOMAIN", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")
    )
    if action == "config":
        return dict(registration=registration, signup=enrollment.enabled())
    if action in ("signup-request", "signup-verify", "signup-complete"):
        throttle(ip, bucket="enrollment")
        return enrollment.handle(action, p, ip, env.get("HTTP_USER_AGENT", ""))
    if action in ("setup", "activate"):
        from admin_portal import office

        throttle(ip)
        with database() as c:
            return office.setup(c, p) if action == "setup" else office.activate(c, p)
    if action in ("otp", "register"):
        require(
            registration, "Contact the transport office for account activation.", 403
        )
    if action in ("login", "otp", "register"):
        throttle(ip)
        return auth(action, p, ip, env.get("HTTP_USER_AGENT", ""))
    token = security.extract_bearer_token(env.get("HTTP_AUTHORIZATION", ""))
    require(token is not None, "Sign in to continue.", 401)
    with database() as c:
        result = ride.operate(c, token, action, p)
    if action == "report":
        return {**result, **deliver(result["id"])}
    return result


MAX_JSON_BYTES = 16 * 1024


def read_json(env, *, bounded_stream=False):
    require(env["REQUEST_METHOD"] == "POST", "Expected a POST request.", 405)
    media_type = env.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
    require(media_type == "application/json", "Expected application/json.", 415)
    length = env.get("CONTENT_LENGTH")
    if length in (None, ""):
        # WSGI servers may expose a raw socket that cannot safely be read to EOF.
        require(bounded_stream or env.get("wsgi.input_terminated"), "Length required.", 411)
        body = env["wsgi.input"].read(MAX_JSON_BYTES + 1)
        require(len(body) <= MAX_JSON_BYTES, "Payload too large.", 413)
    else:
        require(length.isascii() and length.isdecimal(), "Invalid content length.")
        size = int(length)
        require(size <= MAX_JSON_BYTES, "Payload too large.", 413)
        body = env["wsgi.input"].read(size)
        require(len(body) == size, "Incomplete request body.")
    payload = json.loads(body)
    require(isinstance(payload, dict), "Expected a JSON object.")
    return payload


def local_health():
    if db.is_postgres():
        try:
            with database() as c:
                c.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        except db.DATABASE_ERRORS:
            raise Problem("PostgreSQL unavailable.", 503)
        return {"service": "SJCE Ride", "storage": True, "database": "postgres", "roles": 4}
    uri = ride.DB.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    except sqlite3.Error:
        raise Problem("Local database unavailable.", 503)
    return {"service": "SJCE Ride", "storage": True, "roles": 4}


def app(env, start):
    status = 200
    mime = "application/json; charset=utf-8"
    path = env["PATH_INFO"]
    origin = env.get("HTTP_ORIGIN", "")
    host = env.get("HTTP_HOST", "")
    allow_origin = None
    try:
        if path.startswith("/api/"):
            if origin:
                require(
                    security.is_origin_allowed(origin, host),
                    "Cross-origin request blocked.",
                    403,
                )
                allow_origin = origin.strip().rstrip("/")
            if env["REQUEST_METHOD"] == "OPTIONS":
                start(
                    "204 No Content",
                    [("Content-Length", "0"), *security.security_headers(allow_origin=allow_origin)],
                )
                return [b""]
        if path == "/api/health" and env["REQUEST_METHOD"] in ("GET", "POST"):
            data = json.dumps(local_health()).encode()
        elif path.startswith("/api/"):
            payload = read_json(env)
            with push.after_save():
                data = json.dumps(api(path[5:], payload, env), allow_nan=False).encode()
        else:
            require(env["REQUEST_METHOD"] in ("GET", "HEAD"), "Method not allowed.", 405)
            f = static_file(path)
            require(f.is_file(), "Not found.", 404)
            data = f.read_bytes()
            mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if f.suffix == ".js":
                mime = "text/javascript"
            if env["REQUEST_METHOD"] == "HEAD":
                data = b""
    except Problem as e:
        status = e.status
        data = json.dumps(error_payload(e)).encode()
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        status = 400
        data = b'{"error":"Invalid request fields."}'
    except Exception as exc:
        if os.getenv("RIDE_DEBUG") == "1":
            traceback.print_exc()
        else:
            print("SERVER_ERROR", type(exc).__name__, security.redact(path), file=sys.stderr, flush=True)
        status = 500
        data = b'{"error":"Server error. Please retry."}'
    start(
        str(status) + " " + HTTPStatus(status).phrase,
        [
            ("Content-Type", mime),
            ("Content-Length", str(len(data))),
            *security.security_headers(
                is_asset=path.startswith("/assets/"), allow_origin=allow_origin
            ),
        ],
    )
    return [data]


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    request_queue_size = 64


class Quiet(WSGIRequestHandler):
    timeout = 15

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ride.init()
    port = int(os.getenv("PORT", "8765"))
    with make_server(
        "127.0.0.1", port, app, server_class=Server, handler_class=Quiet
    ) as server:
        url = f"http://127.0.0.1:{port}/"
        print("SJCE Ride", url, "| Ctrl+C to stop", flush=True)
        if "--open" in sys.argv:
            import webbrowser

            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
