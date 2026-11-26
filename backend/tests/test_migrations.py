import sqlite3

import pytest

from ttm import db
from ttm.config import settings


def version(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def test_fresh_database_is_stamped_with_the_latest_version():
    db.conn()
    assert version(settings.db_path) == len(db.MIGRATIONS)


def test_wal_mode_is_on():
    assert db.conn().execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_legacy_unversioned_database_keeps_its_data_and_gets_stamped():
    # what an install from before versioning looks like: the v1 tables, user_version 0, real rows
    c = sqlite3.connect(settings.db_path)
    c.executescript(db.MIGRATIONS[0])
    c.execute("INSERT INTO kv VALUES('u','language','\"fr\"')")
    c.commit()
    assert c.execute("PRAGMA user_version").fetchone()[0] == 0
    c.close()
    assert db.kv_get("u", "language") == "fr"
    assert version(settings.db_path) == len(db.MIGRATIONS)


def test_reopening_does_not_remigrate(caplog):
    db.conn()
    db._conn.close()
    db._conn = None
    with caplog.at_level("INFO", logger="ttm.db"):
        db.conn()
    assert "migrating" not in caplog.text


def test_database_from_a_newer_server_is_refused_untouched():
    c = sqlite3.connect(settings.db_path)
    c.execute(f"PRAGMA user_version={len(db.MIGRATIONS) + 5}")
    c.commit()
    c.close()
    with pytest.raises(RuntimeError, match="newer"):
        db.conn()
    assert db._conn is None
    assert version(settings.db_path) == len(db.MIGRATIONS) + 5


def test_failed_migration_step_leaves_the_version_unchanged(monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, "CREATE TABLE t(x); THIS IS NOT SQL;"])
    c = sqlite3.connect(settings.db_path)
    released = len(db.MIGRATIONS) - 1          # every real migration applied; only the broken last step is pending
    c.executescript("".join(db.MIGRATIONS[:released]) + f"PRAGMA user_version={released};")
    c.close()
    with pytest.raises(sqlite3.Error):
        db.conn()
    assert version(settings.db_path) == released
