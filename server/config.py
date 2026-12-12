"""Central server configuration; environment variables override defaults."""
import os

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
PING_INTERVAL = float(os.getenv("PING_INTERVAL", "3"))
PONG_TIMEOUT = float(os.getenv("PONG_TIMEOUT", "5"))
SEND_TIMEOUT_SECONDS = float(os.getenv("SEND_TIMEOUT_SECONDS", "5"))
DEDUPE_CACHE_SIZE = int(os.getenv("DEDUPE_CACHE_SIZE", "10000"))
SYNC_BATCH_SIZE = int(os.getenv("SYNC_BATCH_SIZE", "500"))
ACK_TIMEOUT_SECONDS = float(os.getenv("ACK_TIMEOUT_SECONDS", "3"))
DB_PATH = os.getenv("CHAT_DB_PATH", "chat.db")
