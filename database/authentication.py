"""Password hashing (bcrypt), login verification and token issuing.

Owner: M4.

Notes
-----
* Passwords are hashed with bcrypt (random salt per hash).  Only the hash is
  stored; the plaintext is never written to the DB or logged.
* ``docs/api_contract.md`` lists ``verify_login(username, password_hash_candidate)``.
  A salted bcrypt hash cannot be recomputed and compared, so ``verify_login``
  here takes the PLAINTEXT password and uses ``bcrypt.checkpw``.
* Tokens are 256-bit random strings (``secrets.token_urlsafe``).  A user has one
  token, reused across logins so the same account can be signed in on several
  phones at once.  (Trade-off: no per-device revocation.)
* bcrypt is deliberately slow (~0.1-0.3 s at 12 rounds).  Call these functions
  from a worker thread, never directly inside an ``async`` handler.
"""
from __future__ import annotations

import os
import secrets
from typing import Optional

import bcrypt

from database import database as db

BCRYPT_ROUNDS = int(os.environ.get("BCRYPT_ROUNDS", "12"))
MAX_PASSWORD_BYTES = 72  # bcrypt ignores/rejects anything longer


def hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if len(raw) > MAX_PASSWORD_BYTES:
        raise ValueError("password longer than 72 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("ascii")


def check_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except ValueError:  # malformed hash or over-long password
        return False


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def register(username: str, password: str) -> db.UserRecord:
    """Create a user and return the record including a fresh token.

    Raises ``DuplicateUserError`` if the username exists.
    """
    return db.register_user(username, hash_password(password), generate_token())


def verify_login(username: str, password: str) -> Optional[db.UserRecord]:
    """Return the user (with token) if the password is right, else ``None``.

    Reuses the stored token, or issues one if the user has none yet.
    """
    stored_hash = db.get_password_hash(username)
    if stored_hash is None or not check_password(password, stored_hash):
        return None
    user = db.get_user_by_username(username)
    if user is None:  # deleted between the two queries
        return None
    if user.token:
        return user
    token = generate_token()
    db.set_token(user.id, token)
    return db.UserRecord(id=user.id, username=user.username, token=token)


# Re-exported so callers only need this module for auth.
validate_token = db.validate_token
