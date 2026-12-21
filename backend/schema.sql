CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    first_name TEXT NOT NULL CHECK (length(trim(first_name)) BETWEEN 1 AND 80),
    last_name TEXT NOT NULL CHECK (length(trim(last_name)) BETWEEN 1 AND 80),
    email TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(email) BETWEEN 3 AND 254),
    phone_number TEXT CHECK (phone_number IS NULL OR length(phone_number) BETWEEN 7 AND 25),
    password_hash TEXT NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
    role TEXT NOT NULL DEFAULT 'USER' CHECK (role IN ('SUPER_ADMIN', 'ADMIN', 'USER')),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login TEXT
);

-- Reject stale management forms without sending the account's email to the browser.
CREATE TABLE IF NOT EXISTS account_revisions (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS bump_account_revision
AFTER UPDATE OF first_name,last_name,email,role,status ON users
WHEN NEW.first_name <> OLD.first_name OR NEW.last_name <> OLD.last_name
     OR NEW.email <> OLD.email OR NEW.role <> OLD.role OR NEW.status <> OLD.status
BEGIN
    INSERT INTO account_revisions(user_id,revision) VALUES (NEW.id,1)
    ON CONFLICT(user_id) DO UPDATE SET revision=revision+1;
END;

CREATE TABLE IF NOT EXISTS pending_tours (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS profile_photos (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    content BLOB NOT NULL
);

-- Keep the reservation after deletion. A recycled user ID cannot claim it.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS email_reservations (
    address_digest BLOB PRIMARY KEY NOT NULL,
    owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS email_reservations_owner ON email_reservations(owner_id);

INSERT INTO email_reservations (address_digest, owner_id)
SELECT email_digest(email), id FROM users WHERE 1
ON CONFLICT(address_digest) DO NOTHING;

CREATE TRIGGER IF NOT EXISTS reserve_registration_email
AFTER INSERT ON users
BEGIN
    SELECT RAISE(ABORT, 'email already reserved')
    WHERE EXISTS (SELECT 1 FROM email_reservations WHERE address_digest = email_digest(NEW.email));
    INSERT INTO email_reservations (address_digest, owner_id) VALUES (email_digest(NEW.email), NEW.id);
END;

CREATE TRIGGER IF NOT EXISTS reserve_profile_email
AFTER UPDATE OF email ON users WHEN NEW.email <> OLD.email
BEGIN
    SELECT RAISE(ABORT, 'email already reserved')
    WHERE EXISTS (SELECT 1 FROM email_reservations
                  WHERE address_digest = email_digest(NEW.email) AND owner_id IS NOT NEW.id);
    INSERT INTO email_reservations (address_digest, owner_id) VALUES (email_digest(NEW.email), NEW.id)
    ON CONFLICT(address_digest) DO NOTHING;
END;
COMMIT;

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY NOT NULL,
    csrf_token TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS profile_student_ids (
    token_hash TEXT PRIMARY KEY REFERENCES sessions(token_hash) ON DELETE CASCADE,
    encrypted_id BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS login_access (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    id_hash TEXT,
    masked_id TEXT,
    CHECK ((id_hash IS NULL AND masked_id IS NULL) OR
           (id_hash IS NOT NULL AND masked_id IS NOT NULL AND id_hash LIKE '$argon2id$%'))
);

CREATE TABLE IF NOT EXISTS admin_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL CHECK(length(trim(body)) BETWEEN 1 AND 2000),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS admin_messages_sender ON admin_messages(sender_id);
-- Sync removals to open chats without retaining message content or authors.
CREATE TABLE IF NOT EXISTS admin_chat_deletions (
    revision INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS track_admin_chat_deletion
AFTER DELETE ON admin_messages
BEGIN
    INSERT INTO admin_chat_deletions(message_id) VALUES (OLD.id);
END;
CREATE TABLE IF NOT EXISTS admin_chat_reads (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    last_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS student_directory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    id_hash TEXT NOT NULL CHECK(id_hash LIKE '$argon2id$%'),
    masked_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registrations (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    matched INTEGER NOT NULL CHECK(matched IN (0,1)),
    submitted_hash TEXT CHECK(submitted_hash LIKE '$argon2id$%'),
    submitted_mask TEXT
);

-- Verification photos are separate from profile pictures and only needed until approval.
CREATE TABLE IF NOT EXISTS registration_cards (
    user_id INTEGER PRIMARY KEY REFERENCES registrations(user_id) ON DELETE CASCADE,
    content BLOB NOT NULL
);
CREATE TRIGGER IF NOT EXISTS clear_card_on_approval AFTER INSERT ON login_access
BEGIN
    DELETE FROM registration_cards WHERE user_id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS clear_card_on_account_change AFTER UPDATE OF role,status ON users
WHEN NEW.role <> 'USER' OR NEW.status <> 'ACTIVE'
BEGIN
    DELETE FROM registration_cards WHERE user_id = NEW.id;
END;

-- A pending or disabled account still owns its ID. Follow the account through
-- email changes and release the reservation only on deletion or ID correction.
CREATE TABLE IF NOT EXISTS student_id_reservations (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    id_hash TEXT NOT NULL,
    masked_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS student_id_mask ON student_id_reservations(masked_id);
CREATE INDEX IF NOT EXISTS directory_id_mask ON student_directory(masked_id);

INSERT OR IGNORE INTO student_id_reservations(user_id, id_hash, masked_id)
SELECT user_id, id_hash, masked_id FROM login_access WHERE id_hash IS NOT NULL;
INSERT OR IGNORE INTO student_id_reservations(user_id, id_hash, masked_id)
SELECT user_id, submitted_hash, submitted_mask FROM registrations WHERE submitted_hash IS NOT NULL;

CREATE TRIGGER IF NOT EXISTS reserve_submitted_id AFTER INSERT ON registrations
WHEN NEW.submitted_hash IS NOT NULL
BEGIN
    INSERT INTO student_id_reservations VALUES (NEW.user_id, NEW.submitted_hash, NEW.submitted_mask);
END;
CREATE TRIGGER IF NOT EXISTS reserve_approved_id AFTER INSERT ON login_access
WHEN NEW.id_hash IS NOT NULL
BEGIN
    INSERT INTO student_id_reservations VALUES (NEW.user_id, NEW.id_hash, NEW.masked_id)
    ON CONFLICT(user_id) DO UPDATE SET id_hash = excluded.id_hash, masked_id = excluded.masked_id;
END;
CREATE TRIGGER IF NOT EXISTS replace_approved_id AFTER UPDATE OF id_hash ON login_access
WHEN NEW.id_hash IS NOT NULL
BEGIN
    INSERT INTO student_id_reservations VALUES (NEW.user_id, NEW.id_hash, NEW.masked_id)
    ON CONFLICT(user_id) DO UPDATE SET id_hash = excluded.id_hash, masked_id = excluded.masked_id;
END;
CREATE TABLE IF NOT EXISTS registration_reads (
    admin_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES registrations(user_id) ON DELETE CASCADE,
    PRIMARY KEY(admin_id, user_id)
);

CREATE TABLE IF NOT EXISTS no_id_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    declined_at TEXT
);
CREATE TRIGGER IF NOT EXISTS clear_stale_no_id_request
AFTER UPDATE OF role,status,email ON users
WHEN NEW.role <> OLD.role OR NEW.status <> OLD.status OR NEW.email <> OLD.email
BEGIN
    DELETE FROM no_id_requests WHERE user_id = NEW.id;
END;

CREATE TABLE IF NOT EXISTS no_id_approvers (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
);

-- Keep links and open management forms from pointing at a replacement account.
CREATE TABLE IF NOT EXISTS deleted_user_high_water (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    last_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS deletion_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    target_name TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','deleted','rejected','cancelled')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TEXT,
    read_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pending_user_deletion ON deletion_requests(requester_id,target_id)
    WHERE state = 'pending';
CREATE INDEX IF NOT EXISTS admin_decisions ON deletion_requests(requester_id,id DESC);

CREATE TRIGGER IF NOT EXISTS cancel_stale_deletions
AFTER UPDATE OF role,status,email ON users
WHEN NEW.role <> OLD.role OR NEW.status <> OLD.status OR NEW.email <> OLD.email
BEGIN
    UPDATE deletion_requests SET state = 'cancelled', decided_at = CURRENT_TIMESTAMP
    WHERE state = 'pending' AND (target_id = NEW.id OR requester_id = NEW.id);
END;

CREATE TABLE IF NOT EXISTS login_context (
    token_hash TEXT PRIMARY KEY REFERENCES sessions(token_hash) ON DELETE CASCADE,
    portal TEXT NOT NULL CHECK (portal IN ('user','admin')),
    login_role TEXT NOT NULL CHECK (login_role IN ('USER','ADMIN','SUPER_ADMIN'))
);

-- Sessions from before the approval requirement have no verified login context.
DELETE FROM sessions WHERE user_id IS NOT NULL AND NOT EXISTS
    (SELECT 1 FROM login_context c WHERE c.token_hash = sessions.token_hash);

CREATE TABLE IF NOT EXISTS password_resets (
    session_hash TEXT PRIMARY KEY NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
    email TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    code_mac TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    resend_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    verified_until INTEGER
);
CREATE INDEX IF NOT EXISTS resets_user ON password_resets(user_id);

CREATE TRIGGER IF NOT EXISTS cancel_password_resets
AFTER UPDATE OF password_hash, email, status, role ON users
WHEN NEW.password_hash <> OLD.password_hash OR NEW.email <> OLD.email
     OR NEW.status <> OLD.status OR NEW.role <> OLD.role
BEGIN
    DELETE FROM password_resets WHERE user_id = OLD.id;
END;

CREATE TABLE IF NOT EXISTS login_limits (
    bucket TEXT PRIMARY KEY NOT NULL,
    attempts INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS login_limits_expiry ON login_limits(expires_at);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
    description TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 1500),
    category TEXT NOT NULL,
    condition TEXT NOT NULL,
    image BLOB,
    exchanged INTEGER NOT NULL DEFAULT 0 CHECK (exchanged IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS listings_owner ON listings(owner_id, exchanged);

CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY,
    listing_id INTEGER NOT NULL REFERENCES listings(id),
    offer_id INTEGER NOT NULL REFERENCES listings(id),
    sender_id INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'CLOSED')),
    sender_contact TEXT,
    recipient_contact TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (listing_id <> offer_id AND sender_id <> recipient_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS proposal_pending ON proposals(listing_id, offer_id) WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS proposals_sender ON proposals(sender_id);
CREATE INDEX IF NOT EXISTS proposals_recipient ON proposals(recipient_id);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    category TEXT NOT NULL CHECK (category IN ('EXCHANGE', 'ACADEMIC', 'CAMPUS')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    read_at TEXT
);

CREATE INDEX IF NOT EXISTS notifications_user ON notifications(user_id, id DESC);

CREATE TABLE IF NOT EXISTS feed_categories (
    id INTEGER PRIMARY KEY,
    section TEXT NOT NULL CHECK(section IN ('community','deals')),
    name TEXT NOT NULL COLLATE NOCASE,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    UNIQUE(section,name), UNIQUE(id,section)
);
CREATE TABLE IF NOT EXISTS publications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    section TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    author INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    business TEXT, location TEXT, link TEXT, expires TEXT,
    original INTEGER CHECK(original >= 0),
    discounted INTEGER CHECK(discounted >= 0 AND discounted <= original),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(category_id,section) REFERENCES feed_categories(id,section)
);
CREATE INDEX IF NOT EXISTS feed_latest ON publications(section,id DESC);
CREATE INDEX IF NOT EXISTS feed_category ON publications(category_id,id DESC);
CREATE INDEX IF NOT EXISTS feed_author ON publications(author,id DESC);
CREATE TABLE IF NOT EXISTS feed_files (
    name TEXT PRIMARY KEY NOT NULL,
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    mime TEXT NOT NULL,
    content BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS feed_media ON feed_files(publication);
CREATE TABLE IF NOT EXISTS feed_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    author INTEGER NOT NULL REFERENCES users(id),
    parent INTEGER,
    body TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(id,publication),
    FOREIGN KEY(parent,publication) REFERENCES feed_comments(id,publication) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS feed_thread ON feed_comments(publication,id);
CREATE INDEX IF NOT EXISTS feed_parent ON feed_comments(parent);
CREATE TABLE IF NOT EXISTS feed_reactions (
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reaction TEXT NOT NULL CHECK(reaction IN ('like','love','care','haha','wow','sad','angry')),
    PRIMARY KEY(publication,user_id)
);
CREATE TABLE IF NOT EXISTS feed_marks (
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK(kind IN ('reaction','bookmark')),
    PRIMARY KEY(publication,kind,user_id)
);
CREATE INDEX IF NOT EXISTS feed_saved ON feed_marks(user_id,kind,publication);
CREATE TABLE IF NOT EXISTS content_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reporter INTEGER NOT NULL REFERENCES users(id),
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    comment INTEGER,
    reason TEXT NOT NULL,
    resolved_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(comment,publication) REFERENCES feed_comments(id,publication) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS open_report ON content_reports(reporter,publication,ifnull(comment,0))
    WHERE resolved_by IS NULL;
CREATE INDEX IF NOT EXISTS report_queue ON content_reports(resolved_by,publication);
CREATE TABLE IF NOT EXISTS community_acceptances (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- Keep penalties independent of the lifetime of the reported post or comment.
CREATE TABLE IF NOT EXISTS community_bans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    publication INTEGER NOT NULL,
    comment INTEGER,
    reason TEXT NOT NULL,
    stage INTEGER NOT NULL CHECK(stage BETWEEN 1 AND 4),
    state TEXT NOT NULL CHECK(state IN ('active','pending','declined')),
    requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TEXT,
    ends_at TEXT,
    CHECK ((stage=4 AND ends_at IS NULL) OR (stage<4 AND state='active' AND ends_at IS NOT NULL)),
    CHECK ((state='active') = (started_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS community_ban_item ON community_bans(publication,ifnull(comment,0));
CREATE UNIQUE INDEX IF NOT EXISTS community_ban_stage ON community_bans(user_id,stage) WHERE state!='declined';
CREATE INDEX IF NOT EXISTS community_ban_queue ON community_bans(state,id);
CREATE TABLE IF NOT EXISTS community_hidden (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    comment INTEGER,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(comment,publication) REFERENCES feed_comments(id,publication) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS hidden_target ON community_hidden(publication,ifnull(comment,0));
-- Resolve the current author of the exact target, including reports made before a role change.
CREATE VIEW IF NOT EXISTS community_review_items AS
    SELECT r.*, u.id AS author, u.role='SUPER_ADMIN' AS protected
    FROM (
        SELECT id,publication,comment,reason,created_at,0 AS hidden FROM content_reports WHERE resolved_by IS NULL
        UNION ALL
        SELECT id,publication,comment,reason,created_at,1 AS hidden FROM community_hidden
    ) r
    JOIN publications p ON p.id=r.publication AND p.section='community'
    LEFT JOIN feed_comments c ON c.id=r.comment AND c.publication=p.id
    JOIN users u ON u.id=CASE WHEN r.comment IS NULL THEN p.author ELSE c.author END;
CREATE VIEW IF NOT EXISTS community_posts AS
    SELECT p.* FROM publications p WHERE p.section='community'
    AND NOT EXISTS (SELECT 1 FROM community_hidden h WHERE h.publication=p.id AND h.comment IS NULL);
CREATE VIEW IF NOT EXISTS community_comments AS
    SELECT c.* FROM feed_comments c
    WHERE NOT EXISTS (SELECT 1 FROM community_hidden h WHERE h.publication=c.publication AND h.comment=c.id);
CREATE TABLE IF NOT EXISTS moderation_blocks (
    admin INTEGER NOT NULL REFERENCES users(id),
    section TEXT NOT NULL CHECK(section IN ('community','deals')),
    PRIMARY KEY(admin,section)
);
CREATE TABLE IF NOT EXISTS feed_activity (
    notification INTEGER PRIMARY KEY REFERENCES notifications(id) ON DELETE CASCADE,
    publication INTEGER NOT NULL REFERENCES publications(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS feed_activity_post ON feed_activity(publication);
CREATE TRIGGER IF NOT EXISTS remove_post_notifications BEFORE DELETE ON publications
BEGIN
    DELETE FROM notifications WHERE id IN (SELECT notification FROM feed_activity WHERE publication=OLD.id);
END;
CREATE TABLE IF NOT EXISTS feed_limits (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    since INTEGER NOT NULL, actions INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS feed_setup (key TEXT PRIMARY KEY);

-- Library schema
CREATE TABLE IF NOT EXISTS academic_resources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    subject TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN ('Course', 'Tutorial', 'Exam', 'Correction', 'Study guide', 'Project', 'Other')),
    extension TEXT NOT NULL DEFAULT 'pdf',
    shared INTEGER NOT NULL DEFAULT 0 CHECK(shared IN (0,1)),
    content BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS academic_resources_owner ON academic_resources(owner_id, id DESC);
CREATE INDEX IF NOT EXISTS academic_resources_shared ON academic_resources(shared, id DESC);
-- End library schema

CREATE TABLE IF NOT EXISTS resource_favourites (
    resource_id INTEGER NOT NULL REFERENCES academic_resources(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY(resource_id, user_id)
);

CREATE TABLE IF NOT EXISTS timetable_imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('Class','Exam')),
    UNIQUE(user_id,id)
);

CREATE TABLE IF NOT EXISTS calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    batch INTEGER,
    series TEXT,
    day TEXT NOT NULL,
    start TEXT NOT NULL,
    finish TEXT NOT NULL,
    subject TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('Class','Exam')),
    details TEXT NOT NULL,
    FOREIGN KEY(user_id,batch) REFERENCES timetable_imports(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_owner ON calendar_events(user_id, day, start);
CREATE INDEX IF NOT EXISTS exam_days ON calendar_events(user_id, day) WHERE kind='Exam';

-- Apply the same whole-day rule to existing calendars and future exam writes.
DELETE FROM calendar_events AS c WHERE c.kind='Class' AND EXISTS (
    SELECT 1 FROM calendar_events AS e
    WHERE e.user_id=c.user_id AND e.day=c.day AND e.kind='Exam'
);
CREATE TRIGGER IF NOT EXISTS clear_classes_on_exam_insert
AFTER INSERT ON calendar_events WHEN NEW.kind='Exam'
BEGIN
    DELETE FROM calendar_events WHERE user_id=NEW.user_id AND day=NEW.day AND kind='Class';
END;
CREATE TRIGGER IF NOT EXISTS clear_classes_on_exam_move
AFTER UPDATE OF day ON calendar_events WHEN NEW.kind='Exam'
BEGIN
    DELETE FROM calendar_events WHERE user_id=NEW.user_id AND day=NEW.day AND kind='Class';
END;
CREATE TABLE IF NOT EXISTS calendar_migrations (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY(user_id, fingerprint)
);

CREATE UNIQUE INDEX IF NOT EXISTS imported_slot ON calendar_events(user_id, day, start, lower(subject), kind)
    WHERE batch IS NOT NULL;

CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    area TEXT NOT NULL,
    description TEXT NOT NULL,
    latitude REAL NOT NULL CHECK(latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK(longitude BETWEEN -180 AND 180),
    photo BLOB
);

CREATE TABLE IF NOT EXISTS place_reviews (
    place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    guest_hash TEXT,
    stars INTEGER NOT NULL CHECK(stars BETWEEN 0 AND 5),
    comment TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK((user_id IS NULL) <> (guest_hash IS NULL)),
    UNIQUE(place_id, user_id),
    UNIQUE(place_id, guest_hash)
);

CREATE TABLE IF NOT EXISTS wallet_saved_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    demo_number TEXT NOT NULL CHECK(length(demo_number) = 13 AND substr(demo_number, 1, 5) = 'DEMO-'),
    alias TEXT NOT NULL,
    expiry TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE(user_id, demo_number)
);

CREATE TABLE IF NOT EXISTS wallet_transactions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    description TEXT NOT NULL CHECK(length(description) > 0),
    amount_millimes INTEGER NOT NULL CHECK(amount_millimes <> 0),
    recorded_on TEXT,
    request_id TEXT,
    UNIQUE(user_id, request_id)
);

CREATE INDEX IF NOT EXISTS wallet_history ON wallet_transactions(user_id, recorded_on DESC, id DESC);

CREATE TABLE IF NOT EXISTS wallet_payments (
    token_hash TEXT PRIMARY KEY,
    session_hash TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
    amount_millimes INTEGER NOT NULL CHECK(amount_millimes > 0),
    code_hash TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    verified_session TEXT,
    expires_at INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','paid','cancelled','declined'))
);
CREATE INDEX IF NOT EXISTS wallet_payment_session ON wallet_payments(session_hash);

-- Older browser wallets could start with a balance before their first transaction.
CREATE TABLE IF NOT EXISTS wallet_imports (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    opening_millimes INTEGER NOT NULL,
    PRIMARY KEY(user_id, fingerprint)
);
