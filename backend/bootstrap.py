import getpass
import sqlite3
import warnings

import click
from flask.cli import with_appcontext

from .accounts import InvalidAccount, insert_user, is_duplicate_email, password_hash, profile_fields
from .db import db, write_transaction


def ensure_no_super_admin(connection):
    if connection.execute("SELECT 1 FROM users WHERE role = 'SUPER_ADMIN' LIMIT 1").fetchone():
        raise click.ClickException("A super administrator already exists.")


@click.command("init-super-admin")
@with_appcontext
def init_super_admin():
    """Create the first SUPER_ADMIN from an interactive terminal."""
    ensure_no_super_admin(db())
    try:
        fields = profile_fields({
            "first_name": click.prompt("First name"),
            "last_name": click.prompt("Last name"),
            "email": click.prompt("Email"),
        })
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("Password: ")
            confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            raise InvalidAccount("Passwords did not match.")
        encoded = password_hash(password)
        with write_transaction() as connection:
            ensure_no_super_admin(connection)
            insert_user(fields, encoded, role="SUPER_ADMIN")
    except (getpass.GetPassWarning, EOFError) as error:
        raise click.ClickException("Run this command in an interactive terminal.") from error
    except InvalidAccount as error:
        raise click.ClickException(str(error)) from error
    except sqlite3.IntegrityError as error:
        if not is_duplicate_email(error):
            raise
        raise click.ClickException("Use an email address that is not already registered.") from error
    click.echo("Super administrator created.")
