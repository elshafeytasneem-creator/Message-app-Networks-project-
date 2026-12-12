PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    token TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username ON users(username);
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_token ON users(token);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    creator_id INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (group_id, user_id),
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    msg_id TEXT NOT NULL,
    sender_id INTEGER NOT NULL,
    recipient_id INTEGER,
    group_id INTEGER,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (sender_id) REFERENCES users(id),
    FOREIGN KEY (recipient_id) REFERENCES users(id),
    FOREIGN KEY (group_id) REFERENCES groups(id),
    CHECK (
        (recipient_id IS NULL AND group_id IS NOT NULL)
        OR
        (recipient_id IS NOT NULL AND group_id IS NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_msg_id ON messages(msg_id);
CREATE INDEX IF NOT EXISTS ix_messages_recipient_seq
    ON messages(recipient_id, seq);
CREATE INDEX IF NOT EXISTS ix_messages_group_seq
    ON messages(group_id, seq);
CREATE INDEX IF NOT EXISTS ix_messages_sender_seq
    ON messages(sender_id, seq);

CREATE TABLE IF NOT EXISTS database_identity (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
INSERT OR IGNORE INTO database_identity VALUES (1, lower(hex(randomblob(16))));
