"""Local transport office provisioning commands. Run on the database host."""

import argparse, getpass, base64, os, secrets, re
from shared import security
from student_teacher_driver import ride
from student_teacher_driver.ride import database, require, password, one


def assign(c, role, route, stop, buses):
    net = ride.network(c)
    ROUTES, BUSES = net["routes"], net["buses"]
    if role == "driver":
        require(
            buses and all(b in BUSES for b in buses.split(",")),
            "Supply comma separated authorized bus numbers.",
        )
        return None, None, buses
    require(
        route in ROUTES and stop in ROUTES[route][:-1],
        "Check route and stop in shared/network.json.",
    )
    return route, stop, ""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("pending")
    office = actions.add_parser("add-admin")
    office.add_argument("id", type=str.upper)
    office.add_argument("name")
    office.add_argument("email", type=str.lower)
    office.add_argument("scope", nargs="?", default="Super Administrator", choices=["Super Administrator"])
    for cmd in ["add", "approve", "reset", "disable"]:
        p = actions.add_parser(cmd)
        p.add_argument("id", type=str.upper)
        if cmd == "add":
            p.add_argument("role", choices=["student", "teacher", "driver"])
            p.add_argument("name")
        if cmd in ("approve", "add"):
            p.add_argument("--route")
            p.add_argument("--stop")
            p.add_argument("--buses")
    actions.add_parser("reports")
    actions.add_parser("cleanup")
    actions.add_parser("security-log")
    bkp = actions.add_parser("backup")
    bkp.add_argument("dest")
    vbkp = actions.add_parser("verify-backup")
    vbkp.add_argument("path")
    rot = actions.add_parser("rotate-admin-totp")
    rot.add_argument("id", type=str.upper)
    args = cli.parse_args()
    if args.action == "backup":
        if ride.db.is_postgres():
            cli.error("backup only handles SQLite. Use the PostgreSQL backup tools for this database.")
        info = security.backup_database(ride.DB, args.dest)
        print(f"Backup saved: {info['path']} ({info['bytes']} bytes) sha256={info['sha256']}")
        return
    if args.action == "verify-backup":
        info = security.verify_backup(args.path)
        print(info)
        if not info["ok"]:
            raise SystemExit(1)
        return
    ride.init()
    if args.action in ["add", "reset", "add-admin"]:
        pw = getpass.getpass("Password (15+ characters): ")
        require(
            15 <= len(pw) <= 128 and pw == getpass.getpass("Confirm: "),
            "Check password length (15-128 chars) and confirmation.",
        )
        hashed = password(pw)
    with database() as c:
        if args.action == "cleanup":
            security.cleanup_stale_data(c, ride.now())
            print("Retention cleanup completed.")
            return
        if args.action == "security-log":
            for r in c.execute("SELECT * FROM security_log ORDER BY id DESC LIMIT 100"):
                print(security.redact(dict(r)))
            return
        if args.action == "rotate-admin-totp":
            a = one(c, "SELECT * FROM administrators WHERE uid=?", args.id)
            require(a, "Unknown administrator ID.")
            secret = base64.b32encode(secrets.token_bytes(20)).decode()
            c.execute(
                "UPDATE administrators SET secret=?, last_code=-1 WHERE uid=?",
                (secret, args.id),
            )
            c.execute("DELETE FROM sessions WHERE uid=?", (args.id,))
            security.audit(c, "totp_rotated", actor="cli", target=args.id, severity="high")
            print("New authenticator setup key (store securely):", secret)
            return
        if args.action == "pending":
            for r in c.execute("SELECT id,role,name,email FROM users WHERE active=0"):
                print(*r)
            return
        if args.action == "reports":
            for r in c.execute("SELECT * FROM reports ORDER BY id DESC"):
                print(dict(r))
            return
        u = one(c, "SELECT * FROM users WHERE id=?", args.id)
        if args.action == "add-admin":
            ride.db.lock_update(c, "first-office")
            require(not one(c, "SELECT uid FROM administrators LIMIT 1"),
                    "The transport office already has an administrator.")
            domain = os.environ.get("RIDE_DOMAIN", "").lower()
            require(
                domain
                and re.fullmatch(r"[a-z0-9._+-]+@" + re.escape(domain), args.email),
                "Use the configured RIDE_DOMAIN.",
            )
            require(
                not u
                and args.id.strip()
                and args.name.strip()
                and not one(c, "SELECT id FROM users WHERE email=?", args.email),
                "Provide a unique ID and email.",
            )
            secret = base64.b32encode(secrets.token_bytes(20)).decode()
            c.execute(
                "INSERT INTO users(id,name,role,email,hash) VALUES(?,?,'admin',?,?)",
                (args.id, args.name, args.email, hashed),
            )
            c.execute(
                "INSERT INTO administrators(uid,scope,secret) VALUES(?,?,?)",
                (args.id, args.scope, secret),
            )
            print(
                "Private authenticator setup key (time-based, 6 digits, 30 seconds):",
                secret,
            )
            return
        if args.action == "add":
            require(
                not u and args.id.strip() and args.name.strip(),
                "Check ID and name. ID must be unique.",
            )
            a = assign(c, args.role, args.route, args.stop, args.buses)
            c.execute(
                "INSERT INTO users(id,role,name,hash,route,stop,buses) VALUES(?,?,?,?,?,?,?)",
                (args.id, args.role, args.name, hashed, *a),
            )
        else:
            require(u, "Unknown ID.")
            if args.action == "approve":
                require(u["active"] == 0, "Only pending accounts can be approved.")
                a = assign(c, u["role"], args.route, args.stop, args.buses)
                c.execute(
                    "UPDATE users SET active=1,route=?,stop=?,buses=? WHERE id=?",
                    (*a, args.id),
                )
            elif args.action == "disable":
                c.execute("UPDATE users SET active=-1 WHERE id=?", (args.id,))
            else:
                c.execute("UPDATE users SET hash=? WHERE id=?", (hashed, args.id))
                security.clear_auth_failures(c, security.lockout_key(u["role"], args.id))
                security.audit(c, "password_reset", actor="cli", target=args.id, severity="warn")
            c.execute("DELETE FROM sessions WHERE uid=?", (args.id,))
        print("Saved", args.id)


if __name__ == "__main__":
    try:
        main()
    except ride.Problem as e:
        raise SystemExit(str(e))
