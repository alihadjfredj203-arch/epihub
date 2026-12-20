import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g


def email_digest(address):
    return hashlib.sha256(address.strip().lower().encode("utf-8")).digest()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.create_function("email_digest", 1, email_digest, deterministic=True)
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db():
    connection = db()
    connection.execute("PRAGMA journal_mode = WAL")
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    before, library = schema.split("-- Library schema")
    library, after = library.split("-- End library schema")
    connection.executescript(before)
    # Rebuild the old PDF-only table atomically. Existing uploads default to private.
    with write_transaction() as connection:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(academic_resources)")}
        upgrade = columns and "shared" not in columns
        if upgrade:
            connection.execute("ALTER TABLE academic_resources RENAME TO private_pdfs")
            connection.execute("DROP INDEX IF EXISTS academic_resources_owner")
        elif columns and "level" not in columns:
            connection.execute("ALTER TABLE academic_resources ADD COLUMN level TEXT NOT NULL DEFAULT ''")
        for statement in library.split(";"):
            if statement.strip():
                connection.execute(statement)
        if upgrade:
            connection.execute(
                """INSERT INTO academic_resources(id, owner_id, title, subject, kind, content, created_at)
                   SELECT id, owner_id, title, subject, kind, content, created_at FROM private_pdfs"""
            )
            connection.execute("DROP TABLE private_pdfs")
    connection.executescript(after)
    # Upgrade the original single-card layout once, without changing wallet records.
    with write_transaction() as connection:
        if connection.execute("PRAGMA table_info(wallet_virtual_cards)").fetchone():
            connection.execute(
                """INSERT INTO wallet_saved_cards (user_id, demo_number, alias, expiry, revision)
                   SELECT user_id, demo_number, alias, expiry, revision FROM wallet_virtual_cards"""
            )
            connection.execute("DROP TABLE wallet_virtual_cards")


@contextmanager
def write_transaction():
    # Reserve the SQLite write lock before reading state that controls a write.
    connection = db()
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
