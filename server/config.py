PORT = 8000
HOST = "0.0.0.0"
DB_PATH = "chat.db"
ACK_RESEND_TIMEOUT_SECONDS = 3
RECONNECT_BACKOFF_SECONDS = (1, 2, 4, 8, 10)
RECONNECT_BACKOFF_CAP_SECONDS = 10

# Seconds to wait before resending an unacknowledged message.
ACK_RESEND_TIMEOUT = 3
# Interval in seconds between WebSocket ping messages.
PING_INTERVAL = 25
# Seconds to wait for a pong response before considering the connection inactive.
PONG_TIMEOUT = 10
# Maximum number of message IDs retained for duplicate detection.
DEDUPE_CACHE_SIZE = 10000

# Per-socket write deadline and offline-sync page size.
SEND_TIMEOUT_SECONDS = 1.0
SYNC_BATCH_SIZE = 200
