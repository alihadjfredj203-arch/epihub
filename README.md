# EPIHUB

EPIHUB uses Flask and SQLite for accounts and authentication. Flask serves the existing HTML, CSS, and JavaScript and renders account forms on the same origin. SQLite stores account data in a local file through Python's built-in driver. You can run the project without installing a separate database server.

## Start on Windows

Open a PowerShell terminal in the EPIHUB folder. Use Python 3.10–3.12.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_ocr.py
.\.venv\Scripts\python.exe -m flask --app backend init-db
.\.venv\Scripts\python.exe -m flask --app backend init-super-admin
$env:EPIHUB_LOCAL_HTTP = "1"
.\.venv\Scripts\python.exe -m flask --app backend run
```

Open <http://127.0.0.1:5000/>. Sign in with the super administrator you created, or use **Get Started** to register a regular account. For subsequent starts, run the last two commands. The database is initialized automatically if needed. Stop the server with Ctrl+C.

The setup command prompts for the first super administrator's name, email, and password. Enter a password of at least 15 characters when prompted. The password entry is hidden, and the command stops once a super administrator exists. Run it before registering an account with the email you intend to use for setup.

New installations use `instance/epihub.sqlite3`. Existing installations automatically reuse `instance/campushub.sqlite3` to preserve account records. SQLite 3.35 or newer is required for exchange updates. Keep that directory private and back up the database through SQLite's backup mechanism while the server is running. To choose a different file, set `EPIHUB_DATABASE` before running both initialization and the server. The local database, SQLite sidecar files, and virtual environment are ignored by Git.

`EPIHUB_LOCAL_HTTP=1` is for local development on loopback. For deployment, omit that setting so cookies require HTTPS, use a production WSGI server with HTTPS, and set `EPIHUB_TRUSTED_HOSTS` to the comma-separated public hostnames. When deploying behind a reverse proxy, configure the deployment to provide a trustworthy client address for IP throttling. [Flask deployment guide](https://flask.palletsprojects.com/en/stable/deploying/)

## How accounts work

- **Registration and login.** Registration creates an active `USER`. Email addresses are normalized and SQLite enforces uniqueness. Passwords use Argon2id. Login records the last successful sign-in and applies a 15-minute rate limit per account and client IP. [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- **Sessions.** The browser receives an opaque HttpOnly cookie. The server looks up its token digest in SQLite and reads the current account role and status on each request. Login rotates the token, sessions expire after eight hours, and logout revokes the current session. Account forms require CSRF tokens. [Flask web security guidance](https://flask.palletsprojects.com/en/stable/web-security/)
- **Profiles.** Active users can edit their own name, email, and optional private phone number. Email and password changes require the current password and sign the account out everywhere. The phone number is visible only in the account owner's profile form.
- **User management.** A `SUPER_ADMIN` can list accounts, open individual profiles, assign roles, and activate or disable accounts. Role and status changes revoke the affected user's sessions. The last active super administrator cannot be demoted or disabled. `ADMIN` is available for future permission design and currently has the same access as `USER`.
- **Student features.** The dashboard and marketplace require sign-in. SQLite stores each account’s calendar events and tracks wallet amounts in integer millimes. The dashboard imports account-specific browser records automatically. Use the recovery panel for older shared browser records only from the account that owns them.
- **Transaction history.** Date filters use campus time (UTC+1) and include both endpoints. Last 7 days includes today and the previous six days. Undated imports appear under All transactions. History shows five entries per page, newest first. Balance and spending totals always cover the entire wallet.

## Student tools

- Use the day, week and month controls to plan your classes and exams. The dashboard shows the next four scheduled events.
- PDFs are private to the uploader and stored in SQLite. The library supports up to 100 files, 8 MB per file and 64 MB total per account.
- Publish an item before proposing an exchange. Accepting an offer closes both listings and competing proposals in one transaction. Students can opt in to sharing a selected contact detail with the other participant. Both must consent before contact details appear. Consent can be withdrawn from the sent or received view.
- Notifications cover uploads, exchange activity and campus announcements. To deliver an actual announcement to active accounts, the server operator can run `python -m flask --app backend publish-announcement "Your announcement"` using the virtual environment.
- Use Ctrl+K to find pages, library materials or marketplace listings. The theme toggle saves your preference on this browser.

## Import a timetable

In **Schedule → Import timetable**, choose classes or exams, then drop a PDF, PNG, or JPEG. The local analyzer reads ruled tables using PDFium text coordinates and French Tesseract OCR. It supports up to six PDF pages, 10 MB per file, and 12 megapixels per image. Use a straight, sharp screenshot with the full header and borders. Check the results against the source because small text and compressed scans can be misread or missed.

For classes, enter semester dates, choose your subgroup, and check the starting week for each alternating session. Week 1 is the Monday-based week containing the semester start. A shared A1/A2 label alone does not specify which practical meets first. For exams select the correct group and check each date. Only selected events are saved. The uploaded document is processed locally and discarded.

**Save as** lets you replace one previous import of the same type. Replacement includes any individual edits to that batch. Personal events and other batches are separate. **Details** opens the event editor. For a recurring series, changing the date moves each occurrence by the same number of days.

The Windows setup script downloads the checksum-pinned Tesseract 5.2.0 NuGet archive and extracts the matching native runtime into the ignored instance directory. French language data comes from [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) under the license in `backend/tessdata-LICENSE`. On Linux use the system Tesseract 5 shared library in place of the Windows setup script.

## Project map

| File | Purpose |
| --- | --- |
| `backend/recognition.py`, `backend/timetables.py` | Read document cells and extract class and exam fields. |
| `backend/schedule.py`, `pages/timetable.html`, `js/timetable.js` | Handle preview, recurring events, private calendar storage and editing. |
| `backend/__init__.py` | Builds the Flask application, serves pages and assets, and registers security hooks. |
| `backend/schema.sql`, `backend/db.py` | Define user, session, and login-limit tables and manage per-request connections and transactions. |
| `backend/accounts.py` | Validates account fields, hashes passwords, and inserts users. |
| `backend/auth.py`, `backend/security.py` | Handle registration, login, logout, session and CSRF checks, role checks, and login limits. |
| `backend/users.py` | Handles profile editing, password changes, and super administrator account management. |
| `backend/exchange.py` | Publishes listings and handles proposals, contact consent and exchanges. |
| `backend/resources.py`, `backend/notifications.py` | Manage private PDFs, unread activity, and campus announcements. |
| `pages/public_shell.html`, `pages/app_shell.html` | Provide the public navigation and signed-in layout. |
| `backend/bootstrap.py` | Implements the interactive first super administrator command. |
| `pages/`, `css/`, `js/` | Store templates, styles, and the existing student features. |
| `tests/test_accounts.py` | Exercises account flows using a temporary SQLite database. |

In database queries, `?` marks a value supplied separately from the SQL text. For example, the login query uses `WHERE email = ?` and passes the normalized email as a parameter. The unique email constraint handles duplicate signups even if they happen at the same time. `write_transaction()` reserves SQLite's write lock before rechecking authorization and committing changes such as account updates and session revocations together.

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Branding and credits

The red and charcoal SVG wordmark and icon are vector adaptations of the supplied EPIHUB references. The shared CSS loads Inter and Montserrat locally under the SIL Open Font License. License files are included under `assets/fonts/` and the Lucide notice is under `assets/branding/`.

The photograph [Façade principale EPI 02](https://commons.wikimedia.org/wiki/File:Fa%C3%A7ade_principale_EPI_02.jpg) by Habib M’henni is used under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/). The resized image and its display crops and overlays are covered by the same license.
