"""Product-level repros for MMV-01, MMV-04 and MMV-05, outside the unit tests.

Usage: PYTHONPATH=<repo>/src python store_probes.py SCRATCH_DIR
Calls only orca_orchestrator.store (no loop, no Worker, no orca command). Every file it makes is
in a fresh folder under SCRATCH_DIR. Prints one JSON object.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from orca_orchestrator.store import open_store
from orca_orchestrator.store.errors import StoreError
from orca_orchestrator.store.store import new_store


def fresh(root: Path) -> Path:
    return Path(tempfile.mkdtemp(dir=root)).resolve()


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def attempt(fn):
    try:
        return {"result": "ok", **(fn() or {})}
    except Exception as exc:  # recorded, not handled
        return {"result": f"{type(exc).__name__}: {str(exc).split(': ', 1)[-1][:120]}"}


def main(root: Path) -> dict:
    out: dict = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}

    # MMV-01: a store published by new_store (as import does), then opened read-only.
    folder = fresh(root)
    db = folder / "store.db"
    with new_store(db):
        pass
    out["new_store_files"] = names(folder)

    def read_only():
        with open_store(db, readonly=True) as store:
            return {"user_version": store.query("PRAGMA user_version")[0][0], "files_after": names(folder)}

    out["new_store_then_readonly"] = attempt(read_only)
    with open_store(db):
        pass
    out["after_one_writer_open"] = names(folder)
    out["readonly_after_writer"] = attempt(read_only)

    # MMV-05: a store file cut to one byte, then opened as a writer.
    folder = fresh(root)
    db = folder / "store.db"
    with open_store(db):
        pass
    for side in ("-wal", "-shm"):
        Path(f"{db}{side}").unlink(missing_ok=True)  # as upstream SQLite leaves it after the last close
    db.write_bytes(b"{")

    def writer_on_one_byte():
        with open_store(db) as store:
            return {"user_version": store.query("PRAGMA user_version")[0][0], "size_after": db.stat().st_size}

    out["one_byte_store_writer"] = attempt(writer_on_one_byte)
    db.write_bytes(b"\xff" * 5000)
    out["5000_byte_store_writer"] = attempt(writer_on_one_byte)
    out["5000_bytes_kept"] = db.read_bytes() == b"\xff" * 5000

    # MMV-04: in-process writer lock after the folder is renamed and recreated (POSIX only).
    if os.name != "nt":
        folder = fresh(root)
        home = folder / "home"
        home.mkdir()
        db = home / "store.db"
        first = open_store(db)
        home.rename(folder / "home-moved")
        home.mkdir()
        out["second_writer_same_path_after_rename"] = attempt(lambda: open_store(db).close())
        out["second_writer_files"] = names(home)
        first.close()
        out["after_first_closed"] = attempt(lambda: open_store(db).close())
    return out


if __name__ == "__main__":
    try:
        result = main(Path(sys.argv[1]))
    except StoreError as exc:
        result = {"aborted": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=1))
