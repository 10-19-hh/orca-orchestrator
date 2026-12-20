"""SQLite behaviours behind the macOS store test failures (MMV-01..03, MMV-05).

Usage: python -I sqlite_probes.py SCRATCH_DIR
Uses only the standard library and a fresh folder under SCRATCH_DIR. It does not import the
product; it shows what the linked SQLite library does on its own. Prints one JSON object.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path


def files(folder: Path) -> dict[str, int]:
    return {p.name: p.stat().st_size for p in sorted(folder.iterdir())}


def fresh(root: Path) -> Path:
    return Path(tempfile.mkdtemp(dir=root)).resolve()


def wal_db(folder: Path) -> Path:
    db = folder / "t.db"
    c = sqlite3.connect(db, isolation_level=None)
    c.execute("PRAGMA journal_mode = WAL")
    c.execute("CREATE TABLE r (id, title)")
    c.close()
    return db


def main(root: Path) -> dict:
    out: dict = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}
    import _sqlite3

    out["_sqlite3"] = Path(_sqlite3.__file__).name

    # MMV-02: what is left next to a WAL database after its last connection closes.
    folder = fresh(root)
    wal_db(folder)
    out["after_last_close"] = files(folder)

    # MMV-01: read-only (mode=ro) open of a WAL database whose -wal/-shm are absent.
    for side in ("t.db-wal", "t.db-shm"):
        (folder / side).unlink(missing_ok=True)
    try:
        r = sqlite3.connect((folder / "t.db").as_uri() + "?mode=ro", uri=True)
        r.execute("PRAGMA user_version").fetchone()
        r.close()
        out["readonly_without_shm"] = {"result": "ok", "files": files(folder)}
    except sqlite3.Error as exc:
        out["readonly_without_shm"] = {"result": f"{type(exc).__name__}: {exc}"}

    # MMV-03: does an uncommitted transaction spill to the WAL when cache_size = 1?
    folder = fresh(root)
    db = wal_db(folder)
    c = sqlite3.connect(db, isolation_level=None)
    c.execute("BEGIN IMMEDIATE")
    c.execute("PRAGMA cache_size = 1")
    spill = c.execute("PRAGMA cache_spill").fetchone()[0]
    for n in range(200):
        c.execute("INSERT INTO r VALUES (?, ?)", (n, "x" * 20000))
    out["uncommitted_spill"] = {"cache_size": 1, "cache_spill": spill,
                                "wal_bytes_before_commit": os.path.getsize(f"{db}-wal")}
    c.execute("ROLLBACK")
    c.close()

    # MMV-05: which short non-database files SQLite opens as an empty database.
    folder = fresh(root)
    db = folder / "t.db"
    empty = []
    for size in (1, 2, 50, 99, 100, 512, 5000):
        for side in ("", "-wal", "-shm", "-journal"):
            Path(f"{db}{side}").unlink(missing_ok=True)
        db.write_bytes(b"{" + b"\xff" * (size - 1))
        try:
            c = sqlite3.connect(db)
            c.execute("CREATE TABLE t (x)")
            c.commit()
            c.close()
            empty.append({"size": size, "result": "opened as empty, overwritten", "now": db.stat().st_size})
        except sqlite3.Error as exc:
            empty.append({"size": size, "result": str(exc)})
    out["short_file"] = empty
    return out


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1])), ensure_ascii=False, indent=1))
