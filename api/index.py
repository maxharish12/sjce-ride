"""Private college storage and optional, isolated short-lived practice trips."""

import os, re, json, zlib, sqlite3, time, sys
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from shared import db as storage, security, push
from student_teacher_driver import ride


# Increment when ride.init() must upgrade existing private snapshots.
SNAPSHOT_VERSION = 5


class Conflict(Exception):
    pass


def stored_request(path, body=None, etag=None):
    token = os.environ["BLOB_READ_WRITE_TOKEN"]
    store = token.split("_")[3].lower()
    if not re.fullmatch("[a-z0-9]+", store):
        raise RuntimeError("Invalid store configuration")
    headers = {"Authorization": "Bearer " + token, "x-api-version": "12"}
    if body is None:
        url = f"https://{store}.private.blob.vercel-storage.com/{path}?cache=0"
        headers["Cache-Control"] = "no-cache"
    else:
        url = "https://vercel.com/api/blob?" + urlencode({"pathname": path})
        headers.update(
            {
                "x-vercel-blob-access": "private",
                "x-content-type": "application/octet-stream",
                "x-add-random-suffix": "0",
                "x-cache-control-max-age": "0",
                "x-allow-overwrite": "1" if etag else "0",
            }
        )
        if etag:
            headers["x-if-match"] = etag
        if path.startswith("temporary/"):
            headers["x-ttl-days"] = "8"
    try:
        with urlopen(
            Request(
                url, data=body, headers=headers, method="GET" if body is None else "PUT"
            ),
            timeout=6,
        ) as resp:
            return resp.read(), resp.headers.get("ETag")
    except HTTPError as ex:
        if body is None and ex.code == 404:
            return None, None
        if body is not None and ex.code in (409, 412):
            raise Conflict()
        raise


def preview():
    return os.getenv("VERCEL_ENV") == "preview"


def practice_config():
    # A provisioned database is the sole authority for all account credentials.
    if storage.provisioned_production() or (preview() and storage.is_postgres()):
        return None
    raw = os.getenv("RIDE_PREVIEW_TRIAL" if preview() else "RIDE_TRIAL")
    if not raw:
        return None
    try:
        config = json.loads(raw)
        if ride.now() >= config["expires"]:
            return None
        accounts = config["accounts"]
        if len(accounts) != 3 or {u["role"] for u in accounts.values()} != {
            "student",
            "teacher",
            "driver",
        }:
            return None
        prefix = "temporary/preview/bus2/" if preview() else "temporary/roles/"
        config["path"] = prefix + ride.digest(raw) + ".bin"
        return config
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def init_practice(db, config):
    ride.init()
    with db:
        db.execute(
            "INSERT INTO transport_network(id,config) VALUES(1,?)",
            (json.dumps(config["network"]),),
        )
        db.executemany(
            "INSERT INTO users(id,role,name,hash,route,stop,buses) VALUES(?,?,?,?,?,?,?)",
            [
                (
                    uid,
                    u["role"],
                    u["name"],
                    u["hash"],
                    u.get("route"),
                    u.get("stop"),
                    u.get("buses", ""),
                )
                for uid, u in config["accounts"].items()
            ],
        )


def practice_request(db, action, p, env):
    if action == "login":
        result = server.api(action, p, env)
        result["token"] = "trial." + result["token"]
        return result
    # Limit these sessions to ride operations. Never call office setup,
    # registration, activation, or external delivery for a practice session.
    ride.require(
        action
        in {
            "state",
            "read",
            "report",
            "pickup",
            "prefs",
            "ride-pass",
            "stop-options",
            "ready",
            "start",
            "gps",
            "capacity",
            "arrive",
            "depart",
            "skip",
            "end",
            "logout",
        },
        "Practice accounts only have access to trip features.",
        403,
    )
    token = env["HTTP_AUTHORIZATION"].removeprefix("Bearer trial.")
    with db:
        result = ride.operate(db, token, action, p)
    if "pushKey" in result:
        result["pushKey"] = None
    if "office" in result:
        result["office"] = ""
    if action == "report":
        result["delivery"] = "Saved in the practice trip only."
    return result


def run(action, p, env):
    ride.require(
        os.getenv("VERCEL_ENV", "production") in ("production", "preview"),
        "Unsupported deployment environment.",
        503,
    )
    if storage.provisioned_production():
        if action == "setup":
            raise ride.Problem("Administrator setup is disabled.", 403)
        if action in ("activate", "register", "otp"):
            raise ride.Problem("Contact the transport office to activate your account.", 403)
    if action == "config":
        return server.api(action, p, env)
    if action == "login":
        config = practice_config()
        uid = p.get("id", "").strip().upper()
        account = config and config["accounts"].get(uid)
        if account and account["role"] == p.get("role"):
            try:
                return transact(action, p, env, config)
            except ride.Problem as exc:
                # A college user can have the same ID and a different password.
                if exc.status not in (401, 429):
                    raise
                if exc.status == 429:
                    # A locked practice account must not lock out a real namesake.
                    try:
                        return transact(action, p, env)
                    except ride.Problem as college_error:
                        if college_error.status == 401:
                            raise exc from None
                        raise
    elif env.get("HTTP_AUTHORIZATION", "").startswith("Bearer trial."):
        config = practice_config()
        ride.require(config, "This practice session has expired.", 401)
        return transact(action, p, env, config)
    return transact(action, p, env)


@lru_cache(maxsize=1)
def _ensure_pg_init():
    # The database advisory lock also protects concurrent cold starts.
    ride.init()


def transact(action, p, env, practice=None):
    # Practice accounts always use their own expiring SQLite snapshot.
    if practice:
        path = practice["path"]
    elif storage.is_postgres():
        # Restricted Vercel logins may use tables, never create or change them.
        if not preview() and not storage.provisioned_production():
            _ensure_pg_init()
        return server.api(action, p, env)
    elif preview():
        path = "preview/bus2/transport.bin"
    else:
        path = "college/v1/transport.bin"
    if preview():
        ride.require(os.getenv("BLOB_READ_WRITE_TOKEN"),
                     "Preview storage is unavailable.", 503)
    for attempt in range(3):
        push.reset_attempt()
        raw, etag = stored_request(path)
        if raw is not None and not etag:
            raise RuntimeError("Missing storage version")
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        binding = ride.REQUEST_DB.set(db)
        try:
            if raw is not None:
                db.deserialize(zlib.decompress(raw))
            upgrade = db.execute("PRAGMA user_version").fetchone()[0] < SNAPSHOT_VERSION
            if raw is None and practice:
                ride.require(action == "login", "Sign in to continue.", 401)
                init_practice(db, practice)
            elif raw is None:
                ride.require(
                    action == "setup",
                    (
                        "Check your role, ID and password."
                        if action == "login"
                        else "Sign in to continue."
                    ),
                    401,
                )
                ride.init()
            elif upgrade:
                ride.init()
            if upgrade:
                db.execute(f"PRAGMA user_version = {SNAPSHOT_VERSION}")
            db.execute("PRAGMA foreign_keys=ON")
            before = db.total_changes
            error = None
            try:
                if practice:
                    result = practice_request(db, action, p, env)
                else:
                    result = server.api(action, p, env)
            except ride.Problem as failure:
                # Login and OTP failures commit counters and audit events before
                # raising. Save them with the same conditional write as a success.
                if action not in ("login", "register") or db.total_changes == before:
                    raise
                error = failure
            # DDL and version changes alone do not increment total_changes.
            if upgrade or db.total_changes != before:
                data = zlib.compress(db.serialize(), 3)
                try:
                    stored_request(path, data, etag)
                except Conflict:
                    time.sleep(0.08 * (attempt + 1))
                    continue
            if error:
                raise error
            return result
        finally:
            ride.REQUEST_DB.reset(binding)
            db.close()
    raise ride.Problem("Trip updated in another tab. Please retry.", 409)


def app(environ, start_response):
    from http import HTTPStatus

    code = 200
    op = parse_qs(environ.get("QUERY_STRING", "")).get(
        "op", [environ["PATH_INFO"].split("/")[-1]]
    )[0]
    origin = environ.get("HTTP_ORIGIN", "")
    host = environ.get("HTTP_HOST", "")
    allow_origin = None
    try:
        if origin:
            ride.require(
                security.is_origin_allowed(origin, host),
                "Cross-origin request blocked.",
                403,
            )
            allow_origin = origin.strip().rstrip("/")
        if environ["REQUEST_METHOD"] == "OPTIONS":
            start_response(
                "204 No Content",
                [("Content-Length", "0"), *security.security_headers(allow_origin=allow_origin)],
            )
            return [b""]
        ride.require(security.SAFE_ACTION.fullmatch(op or ""), "Not found.", 404)
        if op == "health" and environ["REQUEST_METHOD"] in ("GET", "POST"):
            postgres = storage.is_postgres()
            configured = postgres or bool(os.getenv("BLOB_READ_WRITE_TOKEN"))
            if postgres and (preview() or storage.provisioned_production()):
                with storage.connect_postgres_transaction() as c:
                    # Check a real server-side read without exposing any account data.
                    state = c.execute(
                        "SELECT EXISTS (SELECT 1 FROM users) AS accounts, "
                        "EXISTS (SELECT 1 FROM transport_network WHERE id = 1) AS routes"
                    ).fetchone()
                    ride.require(state["accounts"] and state["routes"],
                                 "Transport data is not ready.", 503)
            elif preview():
                ride.require(configured, "Preview storage is unavailable.", 503)
                # Probe the same private store used at sign-in, without writing.
                stored_request("preview/bus2/transport.bin")
            result = {
                "service": "SJCE Ride",
                "storage": configured,
                "database": "postgres" if postgres else "blob-sqlite",
                "roles": 4,
            }
        else:
            payload = server.read_json(environ, bounded_stream=True)
            with push.after_save():
                result = run(op, payload, environ)
    except ride.Problem as e:
        code = e.status
        result = server.error_payload(e)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        code = 400
        result = {"error": "Invalid request fields."}
    except HTTPError as e:
        print("Blob service error", e.code, security.redact(op))
        code = 503
        result = {"error": "Storage temporarily unavailable. Please retry."}
    except Exception as e:
        print("Ride API failure", security.redact(op), type(e).__name__)
        code = 503
        result = {"error": "Ride service unavailable. Please retry."}
    content = json.dumps(result).encode()
    start_response(
        f"{code} {HTTPStatus(code).phrase}",
        [
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(content))),
            *security.security_headers(allow_origin=allow_origin),
        ],
    )
    return [content]
