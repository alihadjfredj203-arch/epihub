import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from threading import BoundedSemaphore
from uuid import uuid4

from flask import Blueprint, abort, current_app, g, request

from .db import db, write_transaction
from .holidays import closure
from .security import login_required, require_current_user

bp = Blueprint("schedule", __name__, url_prefix="/schedule")
analysis_slot = BoundedSemaphore(1)


def check(condition, message="Check the event details."):
    if not condition:
        raise ValueError(message)


def day(value):
    try:
        result = date.fromisoformat(value)
        check(result.isoformat() == value and 1900 <= result.year <= 2200, "Check the calendar date.")
        return result
    except (TypeError, ValueError):
        raise ValueError("Enter a valid date.")


def clean(value, required=False):
    check(isinstance(value, str) and len(value) <= 160 and "\0" not in value)
    check(not required or value.strip(), "Complete the required fields.")
    return value.strip()


def analysis_python():
    # Under uWSGI sys.executable can point to the web server itself.
    python = Path(sys.prefix) / "bin" / "python"
    return str(python) if python.is_file() else sys.executable


@bp.post("/analyze")
@login_required
def analyze():
    kind = request.form.get("kind")
    upload = request.files.get("file")
    if not upload or kind not in ("Class", "Exam"):
        return {"error": "Choose a timetable and document type."}, 400
    extension = Path(upload.filename).suffix.lower()[1:]
    content = upload.read(10 * 1024 * 1024 + 1)
    if extension not in ("pdf", "png", "jpg", "jpeg") or not 0 < len(content) <= 10 * 1024 * 1024:
        return {"error": "Choose a PDF, PNG or JPEG up to 10 MB."}, 400
    if not analysis_slot.acquire(blocking=False):
        return {"error": "Another timetable is being analyzed. Try again shortly."}, 429
    try:
        # Isolate native PDF and OCR processing and bound the lifetime of each job.
        process = subprocess.run(
            [analysis_python(), "-m", "backend.recognition", extension, kind],
            cwd=Path(__file__).resolve().parent.parent, input=content, capture_output=True, timeout=65,
        )
        if process.returncode == 2:
            return {"error": "Local OCR is unavailable. Check the OCR installation."}, 503
        if process.returncode:
            current_app.logger.error("Timetable worker exited with status %s", process.returncode)
            return {"error": "Timetable processing failed. Check the file or contact EPIHUB support."}, 422
        events = json.loads(process.stdout)
        if not events or len(events) > 200:
            return {"error": "Unable to recognize timetable. Check the type or try a clearer, cropped table."}, 422
        return {"events": events}
    except subprocess.TimeoutExpired:
        return {"error": "Analysis timed out. Try a smaller document."}, 422
    except (OSError, ValueError):
        current_app.logger.error("Timetable worker unavailable or invalid response")
        return {"error": "Timetable processing is unavailable. Contact EPIHUB support."}, 503
    finally:
        analysis_slot.release()


def event_fields(item, kind):
    check(isinstance(item, dict) and kind in ("Class", "Exam"))
    subject = clean(item.get("subject"), True)
    start = clean(item.get("time"), True)
    finish = clean(item.get("end", ""))
    for value in (start, finish):
        check(not value or re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value), "Check the time.")
    check(not finish or finish > start, "End time must be later than start time.")
    details = {key: clean(item.get(key, "")) for key in ("teacher", "room", "floor", "session", "group", "subgroup")}
    return subject, start, finish, details


def occurrences(item, kind, form):
    if kind == "Exam":
        if form.get("examRange") is not None:
            period = form["examRange"]
            check(isinstance(period, dict), "Check the exam date range.")
            start, end = day(period.get("first")), day(period.get("last"))
            check(start <= end, "The exam period must end on or after its start.")
            offset = item.get("dayOffset")
            check(type(offset) is int and 0 <= offset <= (end-start).days,
                  "The exam period is too short. Check the end date and selected exams.")
            return [start + timedelta(days=offset)], 0
        return [day(item.get("date"))], 0
    first, last = day(form.get("first")), day(form.get("last"))
    check(0 <= (last-first).days <= 366, "Select a semester of up to one year.")
    weekday, interval = item.get("weekday"), item.get("interval")
    check(type(weekday) is int and weekday in range(7) and type(interval) is int and interval in (1, 2),
          "Check weekday and frequency.")
    monday = first - timedelta(days=first.weekday())
    current = monday + timedelta(days=weekday)
    if interval == 2:
        check(item.get("phase") in (1, 2), "Choose the starting week for each alternating class.")
        current += timedelta(weeks=item["phase"]-1)
    dates = []
    while current <= last:
        if current >= first:
            dates.append(current)
        current += timedelta(weeks=interval)
    check(dates, "A class has no dates in the selected semester.")
    return dates, interval


def exam_days(connection, owner):
    return {row["day"] for row in connection.execute(
        "SELECT DISTINCT day FROM calendar_events WHERE user_id=? AND kind='Exam'", (owner,)
    )}


def bulk(connection, owner, form):
    kind = form.get("kind")
    check(kind in ("Class", "Exam"))
    group = clean(form.get("group"), True)
    subgroup = clean(form.get("subgroup", "")).upper()
    items = form.get("events")
    check(isinstance(items, list) and 1 <= len(items) <= 200, "Select at least one event.")
    replace = form.get("replace")
    if replace:
        check(type(replace) is int and 0 < replace < 2**63)
        removed = connection.execute("DELETE FROM timetable_imports WHERE user_id=? AND id=? AND kind=?",
                                     (owner, replace, kind))
        if not removed.rowcount:
            abort(404)
    batch = connection.execute("INSERT INTO timetable_imports(user_id,label,kind) VALUES (?,?,?)",
                               (owner, clean(form.get("label"), True), kind)).lastrowid
    blocked = exam_days(connection, owner) if kind == "Class" else set()
    count = slots = skipped = 0
    for item in items:
        subject, start, finish, details = event_fields(item, kind)
        check(finish and details["group"] == group, "Check the selected group and end times.")
        groups = [part.strip().upper() for part in details["subgroup"].split("/") if part.strip()]
        check(not groups or subgroup in groups, "Choose the matching subgroup.")
        if groups:
            details["subgroup"] = subgroup
        dates, interval = occurrences(item, kind, form)
        if kind == "Class":
            # Filter after expansion so alternating groups stay on their original weeks.
            teaching_dates = [d for d in dates if d.isoformat() not in blocked and not closure(d)]
            skipped += len(dates) - len(teaching_dates)
            dates = teaching_dates
        details["interval"] = interval
        series = uuid4().hex if interval else None
        inserted = connection.executemany(
            """INSERT INTO calendar_events(user_id,batch,series,day,start,finish,subject,kind,details)
               VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            [(owner, batch, series, d.isoformat(), start, finish, subject, kind, json.dumps(details)) for d in dates],
        ).rowcount
        count += int(inserted > 0)
        slots += inserted
    check(not replace or slots, "No new teaching dates or exams. The prior timetable was kept.")
    if not slots:
        connection.execute("DELETE FROM timetable_imports WHERE id=? AND user_id=?", (batch, owner))
    return {"count": count, "slots": slots, "skipped": skipped}


def check_class_date(kind, when, blocked):
    if kind == "Class":
        check(when.isoformat() not in blocked, "You have an exam that day. Choose another date for this class.")
        reason = closure(when)
        check(not reason, f"No classes on {when} ({reason}). Choose a teaching day.")


def personal(connection, owner, form):
    items = form.get("events")
    check(isinstance(items, list) and 0 < len(items) <= 2000)
    if form["action"] == "migrate":
        fingerprint = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
        if not connection.execute("INSERT OR IGNORE INTO calendar_migrations VALUES (?,?)",
                                  (owner, fingerprint)).rowcount:
            return {"count": 0}
    else:
        check(len(items) == 1)
    blocked = exam_days(connection, owner)
    # Legacy files can list a class before its same-day exam.
    blocked.update(item.get("date") for item in items if isinstance(item, dict) and item.get("type") == "Exam")
    count = 0
    for item in items:
        check(isinstance(item, dict))
        kind = item.get("type")
        subject, start, finish, details = event_fields(item, kind)
        when = day(item.get("date"))
        if form["action"] == "migrate" and kind == "Class" and (when.isoformat() in blocked or closure(when)):
            continue
        check_class_date(kind, when, blocked)
        connection.execute(
            """INSERT INTO calendar_events(user_id,day,start,finish,subject,kind,details)
               VALUES (?,?,?,?,?,?,?)""",
            (owner, when.isoformat(), start, finish, subject, kind, json.dumps(details)),
        )
        count += 1
    return {"count": count}


def change(connection, owner, form):
    event_id = form.get("id")
    check(isinstance(event_id, int) and 0 < event_id < 2**63)
    row = connection.execute("SELECT * FROM calendar_events WHERE id=? AND user_id=?", (event_id, owner)).fetchone()
    if not row:
        abort(404)
    series = row["series"] if form.get("series") else None
    if form.get("action") == "delete":
        connection.execute("DELETE FROM calendar_events WHERE user_id=? AND (id=? OR series=?)",
                           (owner, event_id, series))
    else:
        item = form.get("event")
        subject, start, finish, details = event_fields(item, row["kind"])
        if row["batch"]:
            check(finish)
            details["interval"] = json.loads(row["details"])["interval"]
        target = day(item.get("date"))
        blocked = exam_days(connection, owner) if row["kind"] == "Class" else set()
        check_class_date(row["kind"], target, blocked)
        shift = (target - day(row["day"])).days
        # Move later occurrences first when shifting forward to avoid temporary collisions.
        rows = connection.execute("SELECT id,day FROM calendar_events WHERE user_id=? AND (id=? OR series=?) ORDER BY day",
                                  (owner, event_id, series)).fetchall()
        if shift > 0:
            rows.reverse()
        for occurrence in rows:
            new_day = day(occurrence["day"]) + timedelta(days=shift)
            if new_day.isoformat() in blocked:
                connection.execute("DELETE FROM calendar_events WHERE user_id=? AND id=?",
                                   (owner, occurrence["id"]))
                continue
            connection.execute(
                "UPDATE calendar_events SET day=?,start=?,finish=?,subject=?,details=? WHERE user_id=? AND id=?",
                (day(new_day.isoformat()).isoformat(), start, finish, subject, json.dumps(details), owner, occurrence["id"]),
            )
    return {"count": 1}


@bp.route("/events", methods=["GET", "POST"])
@login_required
def events():
    if request.method == "GET":
        owner = g.user["id"]
        rows = db().execute(
            """SELECT id,series,day AS date,start AS time,finish AS end,subject,kind AS type,details
               FROM calendar_events WHERE user_id=? ORDER BY day,start,id""", (owner,),
        )
        result = []
        for row in rows:
            # Preserve existing records, including series moved across a closure.
            if row["type"] == "Class" and closure(date.fromisoformat(row["date"])):
                continue
            item = dict(row)
            item.update(json.loads(item.pop("details")))
            result.append(item)
        batches = db().execute(
            """SELECT t.id, t.label, t.kind, COUNT(e.id) AS entries
               FROM timetable_imports t LEFT JOIN calendar_events e ON e.user_id=t.user_id AND e.batch=t.id
               WHERE t.user_id=? GROUP BY t.id ORDER BY t.id DESC""", (owner,),
        )
        return {"events": result, "batches": [dict(row) for row in batches]}
    try:
        form = json.loads(request.form.get("payload", "{}"))
        check(isinstance(form, dict))
        with write_transaction() as connection:
            owner = require_current_user(connection)["id"]
            if form.get("action") == "import":
                return bulk(connection, owner, form)
            if form.get("action") == "delete_timetable":
                batch = form.get("id")
                check(form.get("confirmed") is True and type(batch) is int and 0 < batch < 2**63,
                      "Select and confirm the timetable to delete.")
                row = connection.execute(
                    """SELECT COUNT(e.id) FROM timetable_imports t LEFT JOIN calendar_events e
                       ON e.user_id=t.user_id AND e.batch=t.id WHERE t.user_id=? AND t.id=? GROUP BY t.id""",
                    (owner, batch),
                ).fetchone()
                if not row:
                    return {"error": "This timetable is no longer available."}, 404
                if type(form.get("entries")) is not int or row[0] != form["entries"]:
                    return {"error": "The timetable changed. Refresh the calendar and try again."}, 409
                # The composite foreign key removes only events belonging to this import.
                connection.execute(
                    "DELETE FROM timetable_imports WHERE user_id=? AND id=?", (owner, batch),
                )
                return {"count": row[0]}
            if form.get("action") in ("migrate", "personal"):
                return personal(connection, owner, form)
            check(form.get("action") in ("edit", "delete"))
            return change(connection, owner, form)
    except sqlite3.IntegrityError:
        return {"error": "This change overlaps an existing copy of the event."}, 409
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        return {"error": str(exc) if type(exc) is ValueError else "Check the event fields."}, 400
