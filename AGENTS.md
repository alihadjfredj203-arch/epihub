# EPIHUB workspace

- Use Flask with Python's built-in SQLite driver for the backend. SQLite replaces the planned MySQL setup. Keep schema definitions in `backend/schema.sql` and bind values through SQLite's `?` placeholders.
- Keep authentication routes, account validation, session handling, and user management in their existing backend modules. Serve the HTML templates and frontend assets through Flask.
- Treat the database as authoritative for sessions, roles, and account status. New registrations receive `USER`. Only an active `SUPER_ADMIN` can change roles or account status. Wait for user direction before adding business permissions.
- Keep password hashes and private phone numbers out of management views and public responses. Exchange contact sharing requires acceptance and consent from both participants. Store local SQLite files in the ignored `instance/` directory by default.
- Reuse the public and authenticated shells, the shared tokens in css/style.css and the local branding assets. Keep the existing database path on upgrades.
- Preserve the existing wallet, calendar, academic library, and marketplace behavior when editing authentication or templates.
- Run `python -m unittest discover -s tests -v` in the project's virtual environment after changing account behavior.
- After every completed project change, automatically commit the task's changes and push the current branch to GitHub (`origin`) without asking for confirmation. Verify the push and report any failure. Leave unrelated local edits untouched.
