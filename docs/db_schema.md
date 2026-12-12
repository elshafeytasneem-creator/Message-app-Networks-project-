# Database Schema

## SQLite Tables

### users
| Column | Type | Rules |
|---|---|---|
| `id` | INTEGER | Primary key |
| `username` | TEXT | Not null, UNIQUE |
| `password_hash` | TEXT | Not null, bcrypt hash |
| `token` | TEXT | Random login token, nullable before login |

### messages
| Column | Type | Rules |
|---|---|---|
| `seq` | INTEGER | Primary key, AUTOINCREMENT |
| `msg_id` | TEXT | Not null, UNIQUE |
| `sender_id` | INTEGER | Foreign key to `users(id)` |
| `recipient_id` | INTEGER | Nullable; private recipient |
| `group_id` | INTEGER | Nullable; group recipient |
| `payload` | TEXT | Not null |
| `created_at` | TEXT | Not null, ISO 8601 timestamp |

### groups
| Column | Type | Rules |
|---|---|---|
| `id` | INTEGER | Primary key |
| `name` | TEXT | Not null |
| `creator_id` | INTEGER | Nullable foreign key to users; current owner |

### group_members
| Column | Type | Rules |
|---|---|---|
| `group_id` | INTEGER | Foreign key, part of primary key |
| `user_id` | INTEGER | Foreign key, part of primary key |

## Constraints
- Exactly one of `recipient_id` or `group_id` must be set.
- `msg_id` is UNIQUE as the last line of dedupe defence.
- `username` is UNIQUE.
- Foreign keys are enabled in SQLite.

## Indexes
- `ux_users_username` on `users(username)`.
- `ux_users_token` on `users(token)`.
- `ux_messages_msg_id` on `messages(msg_id)`.
- `ix_messages_recipient_seq` on `messages(recipient_id, seq)`.
- `ix_messages_group_seq` on `messages(group_id, seq)`.
- `ix_messages_sender_seq` on `messages(sender_id, seq)`.

## Example Queries

### Private history
```sql
SELECT m.seq, m.msg_id, su.username AS sender,
       ru.username AS recipient, m.payload, m.created_at
FROM messages m
JOIN users su ON su.id = m.sender_id
JOIN users ru ON ru.id = m.recipient_id
WHERE m.group_id IS NULL
  AND ((m.sender_id = ? AND m.recipient_id = ?)
       OR (m.sender_id = ? AND m.recipient_id = ?))
ORDER BY m.seq ASC;
```

### Sync messages for a user
```sql
SELECT m.seq, m.msg_id, m.sender_id, m.recipient_id,
       m.group_id, m.payload, m.created_at
FROM messages m
WHERE m.seq > ?
  AND (
       (m.group_id IS NULL AND (m.sender_id = ? OR m.recipient_id = ?))
       OR (m.group_id IS NOT NULL AND EXISTS (
           SELECT 1 FROM group_members gm
           WHERE gm.group_id = m.group_id AND gm.user_id = ?
       ))
  )
ORDER BY m.seq ASC;
```

### Group history
```sql
SELECT m.seq, m.msg_id, u.username AS sender,
       m.group_id, m.payload, m.created_at
FROM messages m
JOIN users u ON u.id = m.sender_id
WHERE m.group_id = ?
ORDER BY m.seq ASC;
```

## Membership lifecycle
Only the current owner invites; all members may leave. Ownership transfers by earliest remaining membership rowid. Empty groups retain IDs/history but have no members or owner. `database_identity` stores a persistent database identifier. Group history queries require a membership check before execution.
