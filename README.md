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

The setup command prompts for the first super administrator's name, email, and password. Enter a password of at least 15 characters when prompted. If the owner already registered and the database has no super administrator, run `python -m flask --app backend init-super-admin --existing` in a trusted terminal and enter the registered email and existing password. Both setup commands stop once a super administrator exists.

Select **Admin** and enter your email and password. Admin login skips the student ID question for the Super Admin and appointed administrators. Old authenticated sessions expire on upgrade. The sole active Super Admin is recognized from SQLite. If a legacy installation has multiple active Super Admin accounts, set `EPIHUB_SUPER_ADMIN_ID` to the intended owner's numeric SQLite user ID before restarting. This setting cannot promote an ordinary account.

Admin sessions open the independent **Admin center** at `/admin`. Use **Pending approvals** or **All users** to require an ID or approve an account without one. When a pending user selects **No ID** and enters valid credentials, one shared request appears in **Pending approvals** and every admin inbox. Any admin may approve or decline it. The first decision closes the request. Declined users must contact an administrator. Approval takes effect on the next login. In **Administrators**, the Super Admin can grant or remove **Allow No ID approvals** for granting access without a request. This permission starts off and changes take effect immediately. Removing it leaves previously approved users unchanged. Sign out and select **User** to use student features. Verify the person's identity before granting access. Student IDs use 4–64 letters, digits, underscores or hyphens and are case-sensitive. The directory and login records store a verification hash and a mask showing the final three characters. After successful ID entry, the owner can reveal the ID in My profile. An encrypted copy is tied to that session and removed when the session is deleted. Existing sessions and Admin logins without ID entry show only the mask. Install the updated requirements before reloading the application. Use **Add admin** with the registered full name, email and student ID to appoint an administrator or replace their ID.

New installations use `instance/epihub.sqlite3`. Existing installations automatically reuse `instance/campushub.sqlite3` to preserve account records. SQLite 3.35 or newer is required for exchange updates. Keep that directory private and back up the database through SQLite's backup mechanism while the server is running. To choose a different file, set `EPIHUB_DATABASE` before running both initialization and the server. The local database, SQLite sidecar files, and virtual environment are ignored by Git.

`EPIHUB_LOCAL_HTTP=1` is for local development on loopback. For deployment, omit that setting so cookies require HTTPS, use a production WSGI server with HTTPS, and set `EPIHUB_TRUSTED_HOSTS` to the comma-separated public hostnames. When deploying behind a reverse proxy, configure the deployment to provide a trustworthy client address for IP throttling. [Flask deployment guide](https://flask.palletsprojects.com/en/stable/deploying/)

## Confirm a wallet payment on a phone

On a trusted private Wi-Fi network, connect the computer and phone to the same network. Stop the usual Flask server and start both local listeners from the project folder in PowerShell.

```powershell
$wifi = (Get-NetIPConfiguration -InterfaceAlias "Wi-Fi").IPv4Address.IPAddress
.\.venv\Scripts\python.exe -m backend.local --phone-ip $wifi
```

Open the dashboard at <http://127.0.0.1:5000/> on the computer. Choose **Campus wallet → Pay with my wallet**, enter an amount and select QR or four-digit code. Scan the QR on your phone or open the displayed link and enter the code. Review the amount and choose **Confirm payment** or **Decline**. Confirmation records an expense in the tracker. No bank, recipient account or real funds are involved.

The phone listener on port 5056 serves only confirmation pages and their styles and fonts. This local launcher uses HTTP. Use a trusted network and keep the link and code private. Anyone with the QR link can approve the request. Requests last five minutes and end on cancellation or sign-out. A new request replaces any pending request in the same desktop session. Restart the launcher if your Wi-Fi address changes. The standard loopback Flask command supports a same-computer preview.

## How accounts work

An email address stays reserved for the first account that uses it. That account can switch back to an earlier address. Only the current address works for login and password recovery. Deleting an account leaves its addresses unavailable. SQLite retains a digest of each normalized address for this check. The first upgrade reserves all current addresses and cannot reconstruct earlier addresses that were already removed. Use the Flask database connection for account writes so the SQLite triggers have access to the registered `email_digest` function.

A student ID belongs to one current account email at a time. Administrators assign IDs after signup. Pending, disabled and access-revoked accounts keep their reservations. A verified email change moves the reservation with the account. Account deletion releases the student ID for registration with a different email. The new account still needs verification or approval. If older accounts share an ID, ID login is blocked until an administrator corrects the conflicting record. The check uses the full case-sensitive ID and allows different IDs with the same visible suffix.

- **Registration and login.** Registration always creates a `USER` and alerts each administrator. New accounts cannot sign in until an administrator reviews them in **Admin center / Pending approvals**. Enter the verified student ID and select **Add ID and approve**, or use **Approve without ID** when authorized. Older directory entries cannot activate new accounts. For optional profile linking after No ID approval, open the account in **All users** and select **Offer an ID for profile linking**. Registration never grants admin access. Email addresses are normalized and SQLite enforces uniqueness. Passwords use Argon2id. Login records the last successful sign-in and applies a 15-minute rate limit per account and client IP. [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- **Admin chat.** The Admin center has one shared text conversation at `/admin/chat`. Active administrators in Admin mode can read earlier messages, including those sent before their appointment. The chat checks for new messages every four seconds while visible. Enter sends and Shift+Enter adds a line break. Deleting an account removes its messages.
- **Account deletion.** Regular users and administrators can delete their own accounts after password confirmation in My profile. Only the Super Admin can delete someone else?s account. The Super Admin account is protected. Other admins can request deletion of regular users. The Admin center bell shows pending requests to the Super Admin and personal decisions to each requester. Rejecting a request leaves the account intact. Approval deletes the account and its linked data, including documents, listings, exchange proposals, calendar and wallet records. The email remains reserved. The request history retains the target name and decision.
- **Sessions.** The browser receives an opaque HttpOnly cookie. The server looks up its token digest in SQLite and reads the current account role and status on each request. Login rotates the token, sessions expire after eight hours, and logout revokes the current session. Account forms require CSRF tokens. [Flask web security guidance](https://flask.palletsprojects.com/en/stable/web-security/)
- **Profiles.** Active users can edit their own name, email, and optional private phone number. Email and password changes require the current password and sign the account out everywhere. The phone number is visible only in the account owner's profile form. Users approved without an ID can link one from My profile when the ID, name and email match an Admin center student directory entry. Linking rotates the session and invalidates other sessions. Future User logins require the ID.
- **User management.** Regular accounts require administrator approval before login. An Admin session can list accounts and approve or revoke regular users’ access. Only the Super Admin can appoint or demote admins and change account status. Changes to approval, role or status revoke the affected user's sessions. User sessions cannot open management pages, including when the same account also has an administrator role.
- **Student features.** The dashboard and marketplace require sign-in. SQLite stores each account’s calendar events and tracks wallet amounts in integer millimes. The dashboard imports account-specific browser records automatically. Use the recovery panel for older shared browser records only from the account that owns them.
- **Simulated card top-ups.** Register a fictional card or generate random details. Each account can save multiple cards, choose one for a top-up, edit it or confirm its deletion. Removing a card preserves the balance and transaction history. The three-digit practice code stays in the browser and is discarded. Never enter real payment details. Demo funds are unlimited, with a slider for 1?500 TND per recharge. Confirmed top-ups change the tracked wallet only. Clearing history preserves the saved card and balance.
- **Transaction history.** Date filters use campus time (UTC+1) and include both endpoints. Last 7 days includes today and the previous six days. Undated imports appear under All transactions. History shows five entries per page, newest first. Balance and spending totals always cover the entire wallet.

## Student tools

- Use the day, week and month controls to plan your classes and exams. The dashboard shows the next four scheduled events.
- The academic library has a shared catalogue and a personal document list. Signed-in users can publish, search and download course materials. Existing PDFs stay private until the owner publishes them. Owners can make a document private or delete it. The catalogue supports PDF, Office, OpenDocument, text, RTF and common image formats. PDFs, images and text have browser previews. Files are stored in SQLite with limits of 100 files, 8 MB per file and 64 MB total per account.
- Publish an item before proposing an exchange. Accepting an offer closes both listings and competing proposals in one transaction. Students can opt in to sharing a selected contact detail with the other participant. Both must consent before contact details appear. Consent can be withdrawn from the sent or received view.
- Notifications cover uploads, exchange activity and campus announcements. To deliver an actual announcement to active accounts, the server operator can run `python -m flask --app backend publish-announcement "Your announcement"` using the virtual environment.
- Use Ctrl+K to find pages, library materials or marketplace listings. The theme toggle saves your preference on this browser.

## Import a timetable

In **Schedule → Import timetable**, choose classes or exams, then drop a PDF, PNG, or JPEG. The local analyzer reads ruled tables using PDFium text coordinates and French Tesseract OCR. It supports up to six PDF pages, 10 MB per file, and 12 megapixels per image. Use a straight, sharp screenshot with the full header and borders. Check the results against the source because small text and compressed scans can be misread or missed.

For classes, enter semester dates, choose your subgroup, and check the starting week for each alternating session. Week 1 is the Monday-based week containing the semester start. A shared A1/A2 label alone does not specify which practical meets first. Only selected events are saved. The uploaded document is processed locally and discarded.

For exams, choose a group and set the first and last dates. The first date anchors the first detected exam day. EPIHUB uses timetable order and the gaps between printed dates or weekdays to fill the preview. Exams on the same day stay together. The last date is an inclusive limit. Review the dates and correct any misread entries before confirming. Unchecking an exam leaves the other dates in place.

**Save as** lets you replace one previous import of the same type. Replacement includes any individual edits to that batch. Personal events and other batches are separate. **Details** opens the event editor. For a recurring series, changing the date moves each occurrence by the same number of days.

### Tunisian teaching calendar

An exam reserves the entire date for that student. Adding, moving or importing an exam permanently removes that day's classes, including manual entries. Other dates in a series stay intact. Class imports skip exam dates. Moving or deleting an exam later does not restore removed classes. Back up the database before upgrading because initialization also removes existing same-day class conflicts.

Class imports skip public holidays and university breaks after calculating weekly or alternating dates. The import summary counts skipped sessions. Existing classes on closed dates stay in SQLite but disappear from all calendar views and upcoming events. Exams remain visible. Weekends and summer dates follow the selected timetable and semester limits unless a confirmed closure applies.

- Fixed holidays recur annually under [presidential decree 2021-223](https://jort.tn/view/journal-officiel/ar/2021/113/decret-presidentiel-2021-223/).
- Ministry circulars [51 for 2025–26](https://www.mes.tn/image.php?id=20100) and [28 for 2026–27](https://www.mes.tn/image.php?id=21088) set university breaks. The last day of classes before each break remains a teaching day.
- Confirmed lunar dates come from [Mouled 2025](https://pm.gov.tn/fr/node/2849), [Eid al-Fitr 2026](https://www.pm.gov.tn/ar/article/blagh-33), [Eid al-Adha 2026](https://pm.gov.tn/ar/article/blagh-34), [Hijri New Year 2026](https://www.tap.info.tn/ar/ويب-سيت-سياسة-Portal-Politic/20292756-غدا-الثلاثاء-مفتتح) and [Mouled 2026](https://www.pm.gov.tn/fr/article/avis-5).

Update `BREAKS` and `CONFIRMED` in `backend/holidays.py` as the ministry and Tunisian authorities publish new dates. The app does not predict lunar dates or fetch calendar updates automatically.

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
| `backend/resources.py`, `backend/notifications.py` | Manage the document catalogue, private files, unread activity, and campus announcements. |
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

The web-sized photographs under `assets/campus/` come from the [EPI Sup photo galleries](https://www.episup.com/fr/photos). Their source pages and original files are listed below.

| Campus photo | EPI Sup album | Original |
|---|---|---|
| `polytechnique.jpg` | [batiment-epi-polytechnique](https://www.episup.com/fr/photos/batiment-epi-polytechnique) | [Source image](https://www.episup.com/sites/default/files/2023-03/IMG_8874-min.JPG) |
| `business.jpg` | [batiment-epi-business-school](https://www.episup.com/fr/photos/batiment-epi-business-school) | [Source image](https://www.episup.com/sites/default/files/2023-03/IMG_8871-min.JPG) |
| `digital.jpg` | [batiment-epi-digital-school](https://www.episup.com/fr/photos/batiment-epi-digital-school) | [Source image](https://www.episup.com/sites/default/files/2023-03/IMG_8855-min.JPG) |
| `reading-room.jpg` | [salle-de-lecture](https://www.episup.com/fr/photos/salle-de-lecture) | [Source image](https://www.episup.com/sites/default/files/2023-03/IMG_8839-min.JPG) |
| `auditorium.jpg` | [auditorium](https://www.episup.com/fr/photos/auditorium) | [Source image](https://www.episup.com/sites/default/files/2020-12/126329996_2741239929459497_7444580181546667865_o.jpg) |
| `student-lounge.jpg` | [salle-des-jeux](https://www.episup.com/fr/photos/salle-des-jeux) | [Source image](https://www.episup.com/sites/default/files/2021-01/IMG_3811-min.JPG) |
| `ai-lab.jpg` | [labo-ia](https://www.episup.com/fr/photos/labo-ia) | [Source image](https://www.episup.com/sites/default/files/2026-03/3_6.jpg) |

## Password recovery on PythonAnywhere

The login page links to `/forgot-password`. Active accounts of every role use the same flow.
[Mailjet Free](https://www.mailjet.com/pricing/) includes 200 emails per day up to 6,000 per
month without a card. PythonAnywhere's [allowlist](https://www.pythonanywhere.com/whitelist/)
includes `api.mailjet.com`. The app uses [Send API v3.1](https://dev.mailjet.com/docs/email-api/send-api-v31/send-basic-email)
over HTTPS with urllib and the host's [proxy settings](https://help.pythonanywhere.com/pages/403ForbiddenError/).
Leave those proxy settings intact. No SMTP port, extra package or background worker is needed.

1. Create a free Mailjet account. Under **My Account > Add a Sender Domain or Address**,
   [add one sender address](https://documentation.mailjet.com/hc/en-us/articles/360042759253-How-to-add-a-sender-address)
   and confirm it via email. With a free mailbox, check spam during testing because delivery can vary.
   Open [API Key Management](https://documentation.mailjet.com/hc/en-us/articles/360043225693-What-is-an-API-key)
   and securely save both the API key and its matching secret key. The secret is displayed only once.
   Use the same Mailjet account for the sender and keys.
2. In a PythonAnywhere Bash console, back up the existing SQLite file with SQLite's backup command
   before upgrading. From the project directory, run the following with the web app's virtual environment active.
   For a custom database, substitute the actual absolute path used by the web app.

   ```bash
   db=instance/campushub.sqlite3
   [ -f "$db" ] || db=instance/epihub.sqlite3
   test -f "$db" && sqlite3 -readonly "$db" ".backup '$HOME/epihub-$(date +%Y%m%d-%H%M%S).sqlite3'"
   ```

   Confirm the backup exists. Run `git pull --ff-only origin main` in the existing checkout.
   Keep the original database path and all existing account records. On reload, the app creates
   the password_resets table, index and invalidation trigger if missing. No reseeding is needed.
3. Generate a private random value once with `python -c "import secrets; print(secrets.token_hex(32))"`.
   In **Web > Code > WSGI configuration file** outside the Git checkout, set the following environment
   variables before importing the Flask app. Replace every placeholder. Keep the secret stable across reloads.
   Preserve the existing import path, database settings and any other trusted hosts in use.

   ```python
   import os
   os.environ["MAILJET_API_KEY"] = "<Mailjet API key>"
   os.environ["MAILJET_SECRET_KEY"] = "<Mailjet secret key>"
   os.environ["EPIHUB_MAIL_FROM"] = "<verified sender email address>"
   os.environ["EPIHUB_RESET_SECRET"] = "<64 hex characters generated above>"
   os.environ["EPIHUB_TRUSTED_HOSTS"] = "epihub.pythonanywhere.com"
   ```

   The first four settings enable recovery. The fifth allows the deployed hostname.
   When switching providers, remove the old provider key and keep the existing reset secret.
   The Mailjet secret key and the EPIHUB reset secret are separate values.
   Keep `EPIHUB_LOCAL_HTTP` unset for HTTPS. Never put credentials in templates, source control,
   browser storage, screenshots or support messages. The app returns 503 for recovery requests
   when credentials are missing or the secret is shorter than 32 characters.

4. Immediately after the existing WSGI code creates `application`, use PythonAnywhere's
   [trusted client IP header](https://help.pythonanywhere.com/pages/WebAppClientIPAddresses)
   so login and recovery limits apply per client. Only use this wrapper behind PythonAnywhere's proxy.

   ```python
   epihub_app = application

   def application(environ, start_response):
       if environ.get("HTTP_X_REAL_IP"):
           environ["REMOTE_ADDR"] = environ["HTTP_X_REAL_IP"]
       return epihub_app(environ, start_response)
   ```

5. Click **Reload** on the Web tab. Use a test account with an inbox you control.
   Request a code, check Mailjet message history, and enter it in the requesting browser.
   Confirm login with the new password and sign-out on another device. If delivery fails, check
   the PythonAnywhere error log for Mailjet errors, sender verification, account activation,
   API key permissions and daily quota. A generic confirmation protects account privacy even on delivery failure.

Codes expire in 10 minutes and allow five attempts. A new code invalidates earlier pending codes.
Sends have a 60-second cooldown and limits of four per address and 20 per IP per hour.
Verification allows ten attempts per address and 40 per IP per 15 minutes. A verified browser
has five minutes to submit a new password of 15 to 128 characters. Resetting consumes all grants
and signs the account out everywhere. The local test suite mocks HTTP delivery and uses disposable databases.
