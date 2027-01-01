"""Security helpers: rate limiting, lockout, GPS validation, audit logs, redaction, encryption, and backups."""

from collections import OrderedDict
import base64
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
from urllib.parse import urlparse

from shared import db

REDACT_KEYS = frozenset(
    {
        "password",
        "pass",
        "hash",
        "token",
        "secret",
        "authorization",
        "http_authorization",
        "code",
        "otp",
        "previewcode",
        "confirm",
        "challenge",
        "proof",
        "phone",
        "smtp_password",
        "blob_read_write_token",
        "ride_encryption_key",
        "ride_trial",
        "ride_vapid_private",
        "subscription",
        "photo",
        "ride_preview_trial",
        "ride_preview_setup_key",
        "ride_setup_key",
        "database_url",
        "ride_production_db_url",
        "ride_integeration_db_url",
        "supabase_db_url",
        "apikey",
        "api_key",
    }
)

CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SAFE_ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$")
SAFE_ACTION = re.compile(r"^[a-z0-9-]{1,40}$")
SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._-]{16,256}$")


def redact(value):
    """Recursively mask sensitive fields before writing logs."""
    if isinstance(value, dict):
        return {
            k: ("[REDACTED]" if str(k).lower() in REDACT_KEYS else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        # Mask Bearer tokens or long secret-like strings embedded in text.
        text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1[REDACTED]", value)
        return CONTROL_CHARS.sub("", text)[:500]
    return value


def clean_text(value, min_len=0, max_len=1200, *, allow_newlines=True):
    """Validate string type, reject null/control chars, trim, and bound length."""
    if not isinstance(value, str):
        return None
    if "\x00" in value:
        return None
    cleaned = value.strip()
    if not allow_newlines:
        cleaned = " ".join(cleaned.splitlines()).strip()
    if CONTROL_CHARS.search(cleaned):
        return None
    if not (min_len <= len(cleaned) <= max_len):
        return None
    return cleaned


def extract_bearer_token(header):
    """Parse an Authorization: Bearer <token> header strictly."""
    if not isinstance(header, str) or not header:
        return None
    scheme, sep, token = header.partition(" ")
    if sep != " " or scheme != "Bearer":
        return None
    token = token.strip()
    if not SAFE_TOKEN.fullmatch(token):
        return None
    return token


class RateLimiter:
    """Thread-safe bounded sliding-window rate limiter to prevent floods and OOM."""

    def __init__(self, max_keys=10000):
        self._lock = threading.Lock()
        self._buckets = OrderedDict()
        self._max_keys = max_keys

    def allow(self, bucket, key, limit, window, now_ts=None):
        stamp = int(time.time()) if now_ts is None else int(now_ts)
        compound = f"{bucket}:{key or 'unknown'}"
        cutoff = stamp - window
        with self._lock:
            hits = [t for t in self._buckets.get(compound, ()) if t > cutoff]
            if len(hits) >= limit:
                self._buckets[compound] = hits
                self._buckets.move_to_end(compound)
                return False
            hits.append(stamp)
            self._buckets[compound] = hits
            self._buckets.move_to_end(compound)
            while len(self._buckets) > self._max_keys:
                self._buckets.popitem(last=False)
            return True

    def clear(self):
        with self._lock:
            self._buckets.clear()


LIMITER = RateLimiter()


# Account lockout thresholds
LOCK_MAX_FAILURES = 5
LOCK_WINDOW_SECONDS = 900      # 15 min window
LOCK_DURATION_SECONDS = 900    # 15 min lockout


def lockout_key(role, uid):
    return f"login:{role}:{uid}".lower()


def lock_seconds_left(c, key, now_ts):
    row = c.execute(
        "SELECT locked_until FROM auth_attempts WHERE key=?", (key,)
    ).fetchone()
    return max(0, row[0] - now_ts) if row and row[0] else 0


def record_auth_failure(c, key, now_ts):
    """Increment failure count and lock account after LOCK_MAX_FAILURES."""
    db.lock_update(c, key)
    row = c.execute(
        "SELECT count, locked_until, updated FROM auth_attempts WHERE key=?", (key,)
    ).fetchone()
    # A concurrent submission must not extend an already active lock.
    if row and row[1] > now_ts:
        return row[0], row[1]
    if not row or row[1] or now_ts - row[2] >= LOCK_WINDOW_SECONDS:
        count = 1
        locked_until = 0
    else:
        count = row[0] + 1
        locked_until = row[1]
    if count >= LOCK_MAX_FAILURES:
        locked_until = now_ts + LOCK_DURATION_SECONDS
    c.execute(
        "INSERT INTO auth_attempts(key, count, locked_until, updated) VALUES(?,?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET count=excluded.count, "
        "locked_until=excluded.locked_until, updated=excluded.updated",
        (key, count, locked_until, now_ts),
    )
    return count, locked_until


def clear_auth_failures(c, key):
    c.execute("DELETE FROM auth_attempts WHERE key=?", (key,))


def audit(c, event, *, actor="", ip="", target="", severity="info", details="", now_ts=None):
    """Write a redacted security event to security_log and warn on high/critical."""
    stamp = int(time.time()) if now_ts is None else int(now_ts)
    safe_details = redact(details)
    if not isinstance(safe_details, str):
        safe_details = json.dumps(safe_details, ensure_ascii=False)[:500]
    safe_actor = redact(str(actor or ""))[:80]
    safe_ip = redact(str(ip or ""))[:64]
    safe_target = redact(str(target or ""))[:120]
    safe_event = str(event)[:64]
    safe_sev = severity if severity in ("info", "warn", "high", "critical") else "info"
    try:
        c.execute(
            """INSERT INTO security_log(created, severity, event, actor, ip, target, details)
               VALUES(?,?,?,?,?,?,?)""",
            (stamp, safe_sev, safe_event, safe_actor, safe_ip, safe_target, safe_details),
        )
    except sqlite3.Error:
        pass
    if safe_sev in ("high", "critical") and os.getenv("RIDE_QUIET_SECURITY_LOGS") != "1":
        payload = dict(
            ts=stamp,
            severity=safe_sev,
            event=safe_event,
            actor=safe_actor,
            ip=safe_ip,
            target=safe_target,
            details=safe_details,
        )
        print("SECURITY_ALERT", json.dumps(payload, ensure_ascii=False), file=sys.stderr, flush=True)


def parse_device(user_agent):
    """Build a short, safe device label from a User-Agent string without storing raw headers."""
    ua = str(user_agent or "")
    browser = (
        "Edge"
        if "Edg/" in ua
        else "Chrome"
        if "Chrome/" in ua
        else "Firefox"
        if "Firefox/" in ua
        else "Safari"
        if "Safari/" in ua
        else "Browser"
        if ua
        else "API Client"
    )
    os_name = (
        "Android"
        if "Android" in ua
        else "iOS"
        if ("iPhone" in ua or "iPad" in ua)
        else "Windows"
        if "Windows" in ua
        else "macOS"
        if "Macintosh" in ua
        else "Linux"
        if "Linux" in ua
        else "Unknown"
    )
    return f"{browser} · {os_name}"[:60]


def check_suspicious_burst(c, event, *, actor="", ip="", now_ts=None, threshold=3, window=900, revoke_sessions=False):
    """Detect repeated high-severity events and optionally trigger automated containment."""
    stamp = int(time.time()) if now_ts is None else int(now_ts)
    since = stamp - window
    if actor:
        count = c.execute(
            """SELECT count(*) FROM security_log
               WHERE created>=? AND actor=? AND severity IN ('high','critical')""",
            (since, str(actor)[:80]),
        ).fetchone()[0]
    elif ip:
        count = c.execute(
            """SELECT count(*) FROM security_log
               WHERE created>=? AND ip=? AND severity IN ('high','critical')""",
            (since, str(ip)[:64]),
        ).fetchone()[0]
    else:
        return False
    if count < threshold:
        return False
    action_taken = "alert"
    if revoke_sessions and actor:
        deleted = c.execute("DELETE FROM sessions WHERE uid=?", (str(actor),)).rowcount
        action_taken = f"revoked_{deleted}_sessions"
    audit(
        c,
        "automated_response",
        actor=actor,
        ip=ip,
        target=event,
        severity="critical",
        details=f"burst={count} window={window}s action={action_taken}",
        now_ts=stamp,
    )
    return True


def haversine_m(a, b):
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def validate_gps_fix(p, trip, stops_map, now_ts):
    """Validate GPS coordinates, timestamp, replay order, speed jump, geofence, and optional shift window.

    Returns (lat, lon, acc, fix_ts) or raises ValueError(message).
    """
    try:
        lat = float(p["lat"])
        lon = float(p["lon"])
        acc = float(p["accuracy"])
        fix_ts = float(p["timestamp"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Invalid location.")

    if not all(math.isfinite(v) for v in (lat, lon, acc, fix_ts)):
        raise ValueError("Invalid location.")
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and 0.0 <= acc <= 5000.0):
        raise ValueError("Invalid location.")
    # Reject stale (>45s old) or far-future (>10s ahead) timestamps.
    if fix_ts < now_ts - 45 or fix_ts > now_ts + 10:
        raise ValueError("Location expired.")
    # Replay protection: client timestamp must strictly advance past last accepted fix.
    last_ts = trip.get("gps_ts")
    if last_ts is not None and fix_ts <= float(last_ts):
        raise ValueError("Stale or replayed location rejected.")

    # Geofence bounding check around configured network stops (when stops exist).
    max_geofence_km = float(os.getenv("RIDE_GEOFENCE_KM", "150"))
    if stops_map and max_geofence_km > 0:
        coords = list(stops_map.values())
        nearest_m = min(haversine_m((lat, lon), pt) for pt in coords)
        if nearest_m > max_geofence_km * 1000:
            raise ValueError("Location is outside the service area.")

    # Unrealistic jump / spoofing detection (~198 km/h ceiling over >500 m displacement).
    prev_lat, prev_lon, prev_gps = trip.get("lat"), trip.get("lon"), trip.get("gps")
    if prev_lat is not None and prev_lon is not None and prev_gps is not None:
        dt = max(1.0, fix_ts - float(last_ts if last_ts is not None else prev_gps))
        moved_m = haversine_m((prev_lat, prev_lon), (lat, lon))
        if moved_m > 500.0 and moved_m / dt > 55.0:
            raise ValueError("Unrealistic GPS jump detected.")

    return lat, lon, acc, fix_ts


def within_shift_window(slot_hhmm, now_ts, ist_tz, margin_hours=3):
    """Return True if current IST time is within ±margin_hours of the scheduled slot."""
    import datetime as dt

    try:
        hh, mm = map(int, str(slot_hhmm).split(":"))
    except (ValueError, AttributeError):
        return True
    current = dt.datetime.fromtimestamp(now_ts, ist_tz)
    cur_min = current.hour * 60 + current.minute
    slot_min = hh * 60 + mm
    diff = abs(cur_min - slot_min)
    diff = min(diff, 1440 - diff)
    return diff <= margin_hours * 60


def encrypt_value(plaintext, key_b64=None):
    """Encrypt a short secret with pure-stdlib HMAC-SHA256 CTR + Encrypt-then-MAC (v1)."""
    raw_key = key_b64 or os.getenv("RIDE_ENCRYPTION_KEY", "")
    if not raw_key:
        raise RuntimeError("RIDE_ENCRYPTION_KEY is not configured.")
    key = base64.urlsafe_b64decode(raw_key.encode())
    if len(key) < 32:
        raise RuntimeError("RIDE_ENCRYPTION_KEY must decode to at least 32 bytes.")
    enc_key = hashlib.sha256(key + b":enc").digest()
    mac_key = hashlib.sha256(key + b":mac").digest()
    nonce = secrets.token_bytes(16)
    data = plaintext.encode("utf-8")
    out = bytearray(len(data))
    for i in range(0, len(data), 32):
        block = hmac.digest(enc_key, nonce + (i // 32).to_bytes(4, "big"), "sha256")
        chunk = data[i : i + 32]
        for j, b in enumerate(chunk):
            out[i + j] = b ^ block[j]
    ciphertext = bytes(out)
    tag = hmac.digest(mac_key, b"v1" + nonce + ciphertext, "sha256")
    return "enc:v1:" + base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_value(stored, key_b64=None):
    """Verify MAC and decrypt a value produced by encrypt_value()."""
    if not isinstance(stored, str) or not stored.startswith("enc:v1:"):
        return stored
    raw_key = key_b64 or os.getenv("RIDE_ENCRYPTION_KEY", "")
    if not raw_key:
        raise RuntimeError("RIDE_ENCRYPTION_KEY is not configured.")
    key = base64.urlsafe_b64decode(raw_key.encode())
    enc_key = hashlib.sha256(key + b":enc").digest()
    mac_key = hashlib.sha256(key + b":mac").digest()
    blob = base64.urlsafe_b64decode(stored.removeprefix("enc:v1:").encode("ascii"))
    if len(blob) < 48:
        raise ValueError("Corrupt encrypted value.")
    nonce, tag, ciphertext = blob[:16], blob[16:48], blob[48:]
    expected = hmac.digest(mac_key, b"v1" + nonce + ciphertext, "sha256")
    if not hmac.compare_digest(expected, tag):
        raise ValueError("Encrypted value failed integrity check.")
    out = bytearray(len(ciphertext))
    for i in range(0, len(ciphertext), 32):
        block = hmac.digest(enc_key, nonce + (i // 32).to_bytes(4, "big"), "sha256")
        chunk = ciphertext[i : i + 32]
        for j, b in enumerate(chunk):
            out[i + j] = b ^ block[j]
    return bytes(out).decode("utf-8")


def generate_encryption_key():
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def cleanup_stale_data(c, now_ts):
    """Enforce retention policies for expired auth state, ended GPS coords, and old audit rows."""
    gps_days = int(os.getenv("RIDE_GPS_RETENTION_DAYS", "7"))
    audit_days = int(os.getenv("RIDE_AUDIT_RETENTION_DAYS", "90"))
    c.execute("DELETE FROM sessions WHERE expires<=?", (now_ts,))
    c.execute("DELETE FROM push_devices WHERE session_hash NOT IN (SELECT token FROM sessions)")
    c.execute("DELETE FROM codes WHERE expires<=?", (now_ts,))
    c.execute("DELETE FROM activations WHERE expires<=?", (now_ts,))
    c.execute("DELETE FROM auth_attempts WHERE updated<=? AND locked_until<=?", (now_ts - 86400, now_ts))
    c.execute(
        """UPDATE trips SET lat=NULL, lon=NULL, accuracy=NULL, gps=NULL, gps_ts=NULL
           WHERE ended IS NOT NULL AND ended<=? AND (lat IS NOT NULL OR lon IS NOT NULL)""",
        (now_ts - gps_days * 86400,),
    )
    c.execute("DELETE FROM security_log WHERE created<=?", (now_ts - audit_days * 86400,))


def secure_file_mode(path):
    """Restrict file permissions to owner read/write where supported (POSIX)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def backup_database(source_path, dest_path):
    """Create a consistent SQLite backup using the online backup API and return metadata."""
    src = Path(source_path).resolve()
    dst = Path(dest_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source database not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    src_conn = sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(tmp))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()
    shutil.move(str(tmp), str(dst))
    secure_file_mode(dst)
    digest = hashlib.sha256(dst.read_bytes()).hexdigest()
    return {"path": str(dst), "bytes": dst.stat().st_size, "sha256": digest}


def verify_backup(backup_path):
    """Run SQLite PRAGMA integrity_check and confirm core tables exist."""
    path = Path(backup_path).resolve()
    if not path.is_file():
        return {"ok": False, "reason": "Backup file missing"}
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        required = {"users", "sessions", "trips", "holds", "reports", "administrators"}
        missing = sorted(required - tables)
        ok = integrity == "ok" and not missing
        return {
            "ok": ok,
            "integrity": integrity,
            "missing_tables": missing,
            "bytes": path.stat().st_size,
        }
    finally:
        conn.close()


def allowed_origins_list():
    raw = os.getenv("RIDE_ALLOWED_ORIGINS", "")
    return {
        o.strip().rstrip("/")
        for o in raw.split(",")
        if o.strip() and SAFE_ORIGIN.fullmatch(o.strip().rstrip("/"))
    }


def is_origin_allowed(origin, host=""):
    """Check Origin header against Host (same-origin) or explicit RIDE_ALLOWED_ORIGINS allowlist."""
    if not origin:
        return True
    normalized = origin.strip().rstrip("/")
    if not SAFE_ORIGIN.fullmatch(normalized):
        return False
    parsed = urlparse(normalized)
    if host and parsed.netloc.lower() == host.strip().lower():
        return True
    return normalized in allowed_origins_list()


def security_headers(is_asset=False, allow_origin=None):
    headers = [
        ("Cache-Control", "public, max-age=86400" if is_asset else "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        (
            "Permissions-Policy",
            "geolocation=(self), camera=(), microphone=(), payment=(), usb=()",
        ),
        ("Cross-Origin-Opener-Policy", "same-origin"),
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
        (
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self' https://tiles.openfreemap.org; img-src 'self' data: https://tiles.openfreemap.org https://server.arcgisonline.com blob:; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        ),
    ]
    if allow_origin:
        headers.extend(
            [
                ("Access-Control-Allow-Origin", allow_origin),
                ("Access-Control-Allow-Methods", "POST, OPTIONS"),
                ("Access-Control-Allow-Headers", "Content-Type, Authorization"),
                ("Vary", "Origin"),
            ]
        )
    return headers
