"""Apply database migrations explicitly:  python scripts/migrate.py [path-to-db]
(The app also applies pending migrations at startup; this command is for ops and CI.)"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.adapters.sqlite_store import SQLiteStore  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SENTINEL_DB", "sentinel.db")
store = SQLiteStore(path)   # applies pending migrations on open
versions = [r[0] for r in store._conn().execute("SELECT version FROM schema_migrations ORDER BY version")]
print(f"{path}: schema at versions {versions}")
