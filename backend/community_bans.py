from calendar import monthrange
from datetime import datetime, timedelta, timezone

from flask import abort

from .notifications import notify

DURATIONS = ("1 day", "1 week", "1 month", "Permanent")


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)


def expiry(start, stage):
    if stage in (1, 2):
        return start + timedelta(days=1 if stage == 1 else 7)
    if stage == 3:
        year = start.year + (start.month == 12)
        month = start.month % 12 + 1
        return start.replace(year=year, month=month, day=min(start.day, monthrange(year, month)[1]))
    return None


def latest(conn, user_id):
    return conn.execute(
        """SELECT stage, state, ends_at FROM community_bans b JOIN users u ON u.id=b.user_id
           WHERE b.user_id=? AND u.role!='SUPER_ADMIN' AND state!='declined' ORDER BY stage DESC LIMIT 1""", (user_id,)
    ).fetchone()


def active(conn, user_id):
    last = latest(conn, user_id)
    if last and last["state"] == "active" and (not last["ends_at"] or last["ends_at"] > str(now_utc())):
        return last
    return None


def next_action(conn, item):
    if item["protected"]:
        return None, None
    if conn.execute(
        "SELECT 1 FROM community_bans WHERE publication=? AND comment IS ?",
        (item["publication"], item["comment"]),
    ).fetchone():
        return "Already reviewed for a Community ban", None
    last = latest(conn, item["author"])
    if last:
        if last["state"] == "pending":
            return "Awaiting Super Admin approval", None
        if not last["ends_at"] or last["ends_at"] > str(now_utc()):
            return "Community ban in effect", None
    return None, last["stage"] + 1 if last else 1


def issue(conn, item, actor, expected_stage):
    if item["protected"]:
        abort(403)
    message, stage = next_action(conn, item)
    if message or stage != expected_stage:
        abort(409, message or "The ban duration has changed. Review the report again.")
    start = now_utc()
    pending = stage == 4
    end = expiry(start, stage)
    conn.execute(
        """INSERT INTO community_bans(user_id, publication, comment, reason, stage, state, requested_by,
                                      decided_by, started_at, ends_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (item["author"], item["publication"], item["comment"], item["reason"], stage,
         "pending" if pending else "active", actor["id"], None if pending else actor["id"],
         None if pending else str(start), str(end) if end else None),
    )
    if not pending:
        notify(conn, item["author"], "CAMPUS", f"You are banned from Community until {end} UTC.")


def review(conn, ban_id, actor, approve):
    row = conn.execute(
        """UPDATE community_bans SET state=?, decided_by=?, started_at=?
           WHERE id=? AND state='pending' AND stage=4
           AND user_id NOT IN (SELECT id FROM users WHERE role='SUPER_ADMIN') RETURNING user_id""",
        ("active" if approve else "declined", actor["id"], str(now_utc()) if approve else None, ban_id),
    ).fetchone()
    if not row:
        abort(409, "This item has already been reviewed or removed.")
    if approve:
        notify(conn, row["user_id"], "CAMPUS", "You are permanently banned from Community.")
