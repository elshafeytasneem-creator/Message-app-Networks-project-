"""Shared pytest setup: make the project root importable and give every test a
fresh, throw-away SQLite file with fast bcrypt."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Fresh database file per test; bcrypt cost lowered so tests stay fast."""
    import database
    from database import authentication

    monkeypatch.setattr(authentication, "BCRYPT_ROUNDS", 4)
    database.configure(str(tmp_path / "test.db"))
    database.init_db()
    yield database
    database.configure(None)
