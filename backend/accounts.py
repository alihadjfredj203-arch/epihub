import re
import unicodedata

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from email_validator import EmailNotValidError, validate_email

from .db import db

ROLES = ("USER", "ADMIN", "SUPER_ADMIN")
STATUSES = ("ACTIVE", "DISABLED")
ID_CONFLICT = "This student ID is already linked to another email. Use the associated email or contact an administrator."
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)

# Use the same verification cost for unknown emails and existing accounts.
dummy_hash = hasher.hash("EPIHUB dummy verification value")


class InvalidAccount(ValueError):
    pass


def email_address(value):
    try:
        validated = validate_email(value.strip(), check_deliverability=False, allow_smtputf8=False)
        return validated.ascii_email.lower()
    except EmailNotValidError as error:
        raise InvalidAccount("Enter a valid email address.") from error


def profile_fields(form):
    names = [unicodedata.normalize("NFC", form.get(key, "").strip())
             for key in ("first_name", "last_name")]
    if any(not 1 <= len(name) <= 80 or any(unicodedata.category(c) == "Cc" for c in name)
           for name in names):
        raise InvalidAccount("Enter a first and last name of up to 80 characters each.")
    phone = form.get("phone_number", "").strip()
    if phone and (not re.fullmatch(r"\+?[0-9 ().-]{7,25}", phone)
                  or not 7 <= sum(c.isdigit() for c in phone) <= 15):
        raise InvalidAccount("Enter a valid phone number or leave it blank.")
    return (*names, email_address(form.get("email", "")), phone or None)


def password_hash(password):
    if not 15 <= len(password) <= 128:
        raise InvalidAccount("Use a password between 15 and 128 characters.")
    return hasher.hash(password)


def student_id(value):
    value = value.strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{4,64}", value):
        raise InvalidAccount("Use 4 to 64 letters, digits, hyphens or underscores for the student ID.")
    return value


def masked_id(value):
    return "X" * (len(value) - 3) + value[-3:]


def protected_id(value):
    value = student_id(value)
    return hasher.hash(value), masked_id(value)


def id_taken(connection, email, value):
    # Call under BEGIN IMMEDIATE so a second writer cannot claim the same ID.
    # The indexed mask only narrows the candidates. Verify the full, case-sensitive ID.
    value = student_id(value)
    mask = masked_id(value)
    candidates = connection.execute(
        """SELECT r.id_hash FROM student_id_reservations r JOIN users u ON u.id = r.user_id
           WHERE r.masked_id = ? AND u.email <> ?
           UNION ALL
           SELECT id_hash FROM student_directory WHERE masked_id = ? AND email <> ?""",
        (mask, email, mask, email),
    )
    return any(matches_password(row["id_hash"], value) for row in candidates)


def names_match(record, first, last):
    def normalized(value):
        return " ".join(value.casefold().split())
    return (normalized(record["first_name"]) == normalized(first)
            and normalized(record["last_name"]) == normalized(last))


def register_student(connection, fields, encoded, submitted):
    first, last, email, _ = fields
    if submitted and id_taken(connection, email, submitted):
        raise InvalidAccount(ID_CONFLICT)
    user_id = insert_user(fields, encoded)
    record = connection.execute("SELECT * FROM student_directory WHERE email = ?", (email,)).fetchone()
    matched = bool(submitted and record and names_match(record, first, last)
                   and matches_password(record["id_hash"], submitted))
    pending = (None, None)
    if matched:
        connection.execute(
            "INSERT INTO login_access(user_id, id_hash, masked_id) VALUES (?, ?, ?)",
            (user_id, record["id_hash"], record["masked_id"]),
        )
        connection.execute("DELETE FROM student_directory WHERE id = ?", (record["id"],))
    elif submitted:
        pending = protected_id(submitted)
    connection.execute(
        "INSERT INTO registrations(user_id, matched, submitted_hash, submitted_mask) VALUES (?, ?, ?, ?)",
        (user_id, matched, *pending),
    )
    return matched


def matches_password(encoded, password):
    if len(password) > 128:
        return False
    try:
        return hasher.verify(encoded, password)
    except VerificationError:
        return False


def insert_user(fields, encoded, role="USER"):
    return db().execute(
        """INSERT INTO users (id, first_name, last_name, email, phone_number, password_hash, role)
           VALUES (MAX(COALESCE((SELECT MAX(id) FROM users), 0),
                       COALESCE((SELECT last_id FROM deleted_user_high_water), 0)) + 1,
                   ?, ?, ?, ?, ?, ?)""",
        (*fields, encoded, role),
    ).lastrowid


def is_duplicate_email(error):
    return str(error) in {"UNIQUE constraint failed: users.email", "email already reserved"}
