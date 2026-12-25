"""Open the SQLite store: settings checked by reading back, step-by-step migrations, one writer.

Rules this module enforces:

* Every connection sets ``foreign_keys=ON`` and ``busy_timeout`` and reads both back; the
  writer also sets ``journal_mode=WAL`` and reads it back. A setting that did not take
  raises PragmaCheckError.
* Writes happen only inside ``Store.write()``, a ``BEGIN IMMEDIATE`` transaction that
  commits on success and rolls back on any exception. An SQLite authorizer refuses
  INSERT/UPDATE/DELETE/DDL/transaction statements anywhere else, and the statement cache
  is off so the authorizer sees every statement.
* One writer per database (WriterLock, an OS lock on ``<db>.writer.lock``). Read-only
  stores take no lock and may be open alongside the writer.
* ``PRAGMA user_version`` is the schema version. A database newer than SCHEMA_VERSION is
  refused before anything is written to it.
* One file is one store: the path is resolved once (links, junctions, spelling), a file
  with more than one hard link is refused, and every write checks that the path still
  names the file that was opened and locked (``_FileIdentity``).
"""

from __future__ import annotations

import os
import sqlite3
import stat
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from .errors import (
    PragmaCheckError,
    ReadOnlyStoreError,
    ReceiptConflictError,
    SchemaVersionError,
    StoreError,
    StoreIdentityError,
    WriteOutsideTransactionError,
)
from .lock import WriterLock, lock_path_for
from .schema import MIGRATIONS, REBUILDS, SCHEMA_VERSION

DEFAULT_BUSY_TIMEOUT_MS = 5000
_SQLITE_HEADER_BYTES = 100

_WRITE_ACTIONS = frozenset(
    getattr(sqlite3, name)
    for name in (
        "SQLITE_INSERT",
        "SQLITE_UPDATE",
        "SQLITE_DELETE",
        "SQLITE_CREATE_INDEX",
        "SQLITE_CREATE_TABLE",
        "SQLITE_CREATE_TEMP_INDEX",
        "SQLITE_CREATE_TEMP_TABLE",
        "SQLITE_CREATE_TEMP_TRIGGER",
        "SQLITE_CREATE_TEMP_VIEW",
        "SQLITE_CREATE_TRIGGER",
        "SQLITE_CREATE_VIEW",
        "SQLITE_CREATE_VTABLE",
        "SQLITE_DROP_INDEX",
        "SQLITE_DROP_TABLE",
        "SQLITE_DROP_TEMP_INDEX",
        "SQLITE_DROP_TEMP_TABLE",
        "SQLITE_DROP_TEMP_TRIGGER",
        "SQLITE_DROP_TEMP_VIEW",
        "SQLITE_DROP_TRIGGER",
        "SQLITE_DROP_VIEW",
        "SQLITE_DROP_VTABLE",
        "SQLITE_ALTER_TABLE",
        "SQLITE_REINDEX",
        "SQLITE_ANALYZE",
    )
    if hasattr(sqlite3, name)
)
_TXN_ACTIONS = frozenset({sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT})
_ALWAYS_DENIED = frozenset({sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH})
# Pragmas that take an argument but only read (PRAGMA table_info(tasks) and the like).
_READING_PRAGMAS = frozenset(
    {
        "table_info",
        "table_xinfo",
        "table_list",
        "index_list",
        "index_info",
        "index_xinfo",
        "foreign_key_list",
        "foreign_key_check",
        "integrity_check",
        "quick_check",
    }
)


def _file_id(path: Path) -> tuple[int, int]:
    info = os.stat(path)
    return info.st_dev, info.st_ino


def _check_single_file(path: Path) -> None:
    """Refuses a store file that another name could open under another lock."""

    if not path.exists():
        if path.suffix != ".db" and path.suffix.lower() == ".db":
            raise StoreIdentityError(f"{path}: a new store is created only with the plain '.db' spelling")
        if path.suffix != ".db" and path.with_name(path.name + ".db").exists():
            raise StoreIdentityError(f"{path}: {path.name}.db is the store here; refusing to create another one")
        return
    if os.stat(path).st_nlink != 1:
        raise StoreIdentityError(f"{path}: the store file has several hard links; refusing to open it")
    if os.name == "nt":  # the writer lock folds case, as Windows does outside case-sensitive folders
        for name in os.listdir(path.parent):
            if name != path.name and name.casefold() == path.name.casefold() and \
                    not os.path.samefile(path.parent / name, path):
                raise StoreIdentityError(f"{path}: {name} differs only in case and is another file")


@dataclass(frozen=True)
class CommandReceipt:
    scope: str
    command_key: str
    payload_digest: str
    result_json: str | None
    created_at: str
    created: bool  # False: this exact command was already recorded (idempotent replay)


class Transaction:
    """The handle ``Store.write()`` yields; valid only inside its ``with`` block."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn: sqlite3.Connection | None = conn

    def _live(self) -> sqlite3.Connection:
        if self._conn is None:
            raise StoreError("this transaction has ended")
        return self._conn

    def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> sqlite3.Cursor:
        return self._live().execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Sequence[Any] | dict[str, Any]]) -> sqlite3.Cursor:
        return self._live().executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[sqlite3.Row]:
        return self._live().execute(sql, params).fetchall()


class Store:
    """One connection to the store. Use ``open_store``; close it (or use ``with``)."""

    def __init__(self, path: Path, *, readonly: bool, busy_timeout_ms: int):
        self.path = path
        self.readonly = readonly
        self.busy_timeout_ms = busy_timeout_ms
        self.migrations_applied: tuple[int, ...] = ()
        self.settings: dict[str, Any] = {}
        self._conn: sqlite3.Connection | None = None
        self._lock: WriterLock | None = None if readonly else WriterLock(path)
        self._writing = False  # inside Store.write(): data and DDL statements allowed
        self._txn_control = False  # the helper itself is issuing BEGIN/COMMIT/ROLLBACK
        self._denied: int | None = None
        self._tx: Transaction | None = None  # the open write() transaction
        self._identity: tuple[tuple[int, int], ...] | None = None  # folder, database, lock file

    # -- opening -------------------------------------------------------------------------

    def _open(self) -> None:
        if self._lock is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _check_single_file(self.path)
            folder = _file_id(self.path.parent)
            self._lock.acquire()
        try:
            self._connect()
            self._configure()
            version = self._user_version()
            if version > SCHEMA_VERSION:
                raise SchemaVersionError(self.path, version, SCHEMA_VERSION)
            if self.readonly:
                if version == 0:
                    raise StoreError(f"{self.path}: not an initialized store (schema version 0)")
                self._check_journal_mode(set_wal=False)
            else:
                self._check_journal_mode(set_wal=True)
                if _file_id(self.path.parent) != folder:
                    raise StoreIdentityError(f"{self.path}: the folder was replaced while the store was opened")
                self._identity = (folder, _file_id(self.path), self._lock.file_id())
                self.check_identity()
                self._migrate(version)
            self._conn.set_authorizer(self._authorize)
        except sqlite3.DatabaseError as exc:
            self.close()
            raise StoreError(f"{self.path}: cannot be read as a store ({exc}); the file was left as it is") from exc
        except BaseException:
            self.close()
            raise

    def check_identity(self) -> None:
        """The path still names the folder, database and lock file this writer opened."""

        if self._identity is None:
            return
        try:
            now = (_file_id(self.path.parent), _file_id(self.path), _file_id(self._lock.path))
        except OSError as exc:
            raise StoreIdentityError(f"{self.path}: the store file is no longer there ({type(exc).__name__})") from None
        if now != self._identity:
            raise StoreIdentityError(f"{self.path}: the path names another file than the one this writer opened")

    def _connect(self) -> None:
        # SQLite's Unix VFS can report a one-byte file as empty. Check the OS size
        # before connecting, under the writer lock for writes. Only a missing path
        # may start a new store; even zero bytes can be a truncated run history.
        try:
            info = self.path.stat()
        except FileNotFoundError:
            if self.readonly:
                raise StoreError(f"{self.path}: no store to open read-only") from None
        except OSError as exc:
            raise StoreError(f"{self.path}: cannot inspect the store ({type(exc).__name__})") from exc
        else:
            if not stat.S_ISREG(info.st_mode):
                raise StoreError(f"{self.path}: not a regular store file")
            if info.st_size < _SQLITE_HEADER_BYTES:
                raise StoreError(f"{self.path}: truncated SQLite header ({info.st_size} bytes); refusing to open")

        if self.readonly:
            target, uri = self.path.as_uri() + "?mode=ro", True
        else:
            target, uri = str(self.path), False
        self._conn = sqlite3.connect(
            target,
            uri=uri,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,  # no implicit transactions: Store.write() owns BEGIN/COMMIT
            cached_statements=0,  # the authorizer must see every statement
        )
        self._conn.row_factory = sqlite3.Row

    def _pragma(self, name: str) -> Any:
        row = self._conn.execute(f"PRAGMA {name}").fetchone()
        return None if row is None else row[0]

    def _configure(self) -> None:
        self._conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        busy = self._pragma("busy_timeout")
        if busy != int(self.busy_timeout_ms):
            raise PragmaCheckError(f"busy_timeout reads back {busy!r}, expected {self.busy_timeout_ms}")
        self._conn.execute("PRAGMA foreign_keys = ON")
        fk = self._pragma("foreign_keys")
        if fk != 1:
            raise PragmaCheckError(f"foreign_keys reads back {fk!r}; this SQLite cannot enforce foreign keys")
        self.settings.update(busy_timeout=busy, foreign_keys=fk)

    def _check_journal_mode(self, *, set_wal: bool) -> None:
        if set_wal:
            self._conn.execute("PRAGMA journal_mode = WAL").fetchall()
        mode = str(self._pragma("journal_mode")).lower()
        if mode != "wal":
            raise PragmaCheckError(f"journal_mode reads back {mode!r}, expected 'wal'")
        self.settings["journal_mode"] = mode

    def _user_version(self) -> int:
        return int(self._pragma("user_version"))

    def _migrate(self, version: int) -> None:
        applied = []
        for target in range(version + 1, SCHEMA_VERSION + 1):
            if target in REBUILDS:  # dropping the old table must not cascade into its children
                self._conn.execute("PRAGMA foreign_keys = OFF")
            try:
                with self.write() as tx:
                    found = int(tx.query("PRAGMA user_version")[0][0])
                    if found != target - 1:
                        raise StoreError(f"{self.path}: schema version changed to {found} during migration")
                    for statement in MIGRATIONS[target - 1]:
                        tx.execute(statement)
                    if target in REBUILDS and tx.query("PRAGMA foreign_key_check"):
                        raise StoreError(f"{self.path}: version {target} would break foreign keys; not migrated")
                    tx.execute(f"PRAGMA user_version = {target}")
            finally:
                if target in REBUILDS:
                    self._conn.execute("PRAGMA foreign_keys = ON")
                    if self._pragma("foreign_keys") != 1:
                        raise PragmaCheckError("foreign_keys did not come back on after the migration")
            applied.append(target)
        final = self._user_version()
        if final != SCHEMA_VERSION:
            raise StoreError(f"{self.path}: schema version is {final} after migrating, expected {SCHEMA_VERSION}")
        self.migrations_applied = tuple(applied)

    # -- write gate ----------------------------------------------------------------------

    def _authorize(self, action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action in _ALWAYS_DENIED:
            return self._deny(action)
        if action in _TXN_ACTIONS:
            return sqlite3.SQLITE_OK if self._txn_control else self._deny(action)
        if action in _WRITE_ACTIONS and not self._writing:
            return self._deny(action)
        if action == sqlite3.SQLITE_PRAGMA and arg2 is not None and not self._writing:
            if str(arg1).lower() not in _READING_PRAGMAS:
                return self._deny(action)  # setting a pragma; reading one is fine
        return sqlite3.SQLITE_OK

    def _deny(self, action: int) -> int:
        self._denied = action
        return sqlite3.SQLITE_DENY

    def _live(self) -> sqlite3.Connection:
        if self._conn is None:
            raise StoreError("the store is closed")
        return self._conn

    @contextmanager
    def write(self) -> Iterator[Transaction]:
        """A BEGIN IMMEDIATE transaction: commit on success, roll back on any exception."""
        conn = self._live()
        if self.readonly:
            raise ReadOnlyStoreError(f"{self.path}: opened read-only")
        if self._writing:
            raise StoreError("Store.write() does not nest")
        self.check_identity()
        self._txn_control = True
        try:
            conn.execute("BEGIN IMMEDIATE")
        finally:
            self._txn_control = False
        self._writing = True
        tx = self._tx = Transaction(conn)
        try:
            yield tx
        except BaseException:
            if conn.in_transaction:  # a full disk, among others, makes SQLite roll back by itself
                self._end(conn, "ROLLBACK")
            raise
        else:
            try:
                self._end(conn, "COMMIT")
            except BaseException:
                if conn.in_transaction:
                    self._end(conn, "ROLLBACK")
                raise
        finally:
            tx._conn = None
            self._tx = None
            self._writing = False

    @property
    def writing(self) -> bool:
        return self._writing

    @contextmanager
    def joined(self) -> Iterator[Transaction]:
        """The open ``write()`` transaction, or a new one: for steps that may be part of a larger one."""

        if self._tx is not None:
            yield self._tx
            return
        with self.write() as tx:
            yield tx

    def _end(self, conn: sqlite3.Connection, statement: str) -> None:
        self._txn_control = True
        try:
            conn.execute(statement)
        finally:
            self._txn_control = False

    # -- reads ---------------------------------------------------------------------------

    def query(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[sqlite3.Row]:
        """Run a read. Writes here raise WriteOutsideTransactionError (use ``write()``)."""
        conn = self._live()
        self._denied = None
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.DatabaseError as exc:
            if self._denied is not None:
                if self.readonly:
                    raise ReadOnlyStoreError(f"{self.path}: opened read-only") from exc
                raise WriteOutsideTransactionError(
                    "writes must go through Store.write() (BEGIN IMMEDIATE)"
                ) from exc
            raise

    @property
    def schema_version(self) -> int:
        return int(self.query("PRAGMA user_version")[0][0])

    # -- command receipts ----------------------------------------------------------------

    def record_command(
        self, scope: str, command_key: str, payload_digest: str, result_json: str | None = None
    ) -> CommandReceipt:
        """Record a command once. The same key and digest again is a no-op that returns the
        stored receipt (created=False); the same key with another digest raises
        ReceiptConflictError and changes nothing."""
        with self.joined() as tx:
            return self._record_command(tx, scope, command_key, payload_digest, result_json)

    @staticmethod
    def _record_command(
        tx: Transaction, scope: str, command_key: str, payload_digest: str, result_json: str | None
    ) -> CommandReceipt:
        sql = (
            "SELECT scope, command_key, payload_digest, result_json, created_at "
            "FROM command_receipts WHERE scope = ? AND command_key = ?"
        )
        rows = tx.query(sql, (scope, command_key))
        created = not rows
        if created:
            tx.execute(
                "INSERT INTO command_receipts (scope, command_key, payload_digest, result_json) VALUES (?, ?, ?, ?)",
                (scope, command_key, payload_digest, result_json),
            )
            rows = tx.query(sql, (scope, command_key))
        row = rows[0]
        if row["payload_digest"] != payload_digest:
            raise ReceiptConflictError(scope, command_key, row["payload_digest"], payload_digest)
        return CommandReceipt(
            scope=row["scope"],
            command_key=row["command_key"],
            payload_digest=row["payload_digest"],
            result_json=row["result_json"],
            created_at=row["created_at"],
            created=created,
        )

    # -- closing -------------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self._conn is None

    def close(self) -> None:
        conn, self._conn = self._conn, None
        try:
            if conn is not None:
                conn.close()
        finally:
            if self._lock is not None:
                self._lock.release()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def open_store(
    path: str | Path, *, readonly: bool = False, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
) -> Store:
    """Create or open the store at ``path`` and bring it to SCHEMA_VERSION.

    The writer (default) takes the single-writer lock, sets WAL and migrates. ``readonly``
    takes no lock, needs an existing store, and never migrates or writes.
    """
    if busy_timeout_ms < 0:
        raise ValueError("busy_timeout_ms must be >= 0")
    store = Store(Path(path).resolve(), readonly=readonly, busy_timeout_ms=busy_timeout_ms)
    store._open()
    return store


@contextmanager
def new_store(path: str | Path) -> Iterator[Store]:
    """A store that appears at ``path`` only when the block succeeds, complete and in one step.

    It is built under another name in the same folder and renamed at the end; on any failure
    nothing is left at ``path``. The writer lock of ``path`` is held throughout. Refused when
    ``path`` exists, or when a WAL or journal of a store that was moved away is still there
    (SQLite would apply it to the new file).
    """

    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    _check_single_file(path)
    lock = WriterLock(path)
    lock.acquire()
    draft = path.with_name(f"{path.stem}.new-{uuid.uuid4().hex[:12]}.db")
    side = [Path(f"{draft}{suffix}") for suffix in ("-wal", "-journal", "-shm")]
    try:
        left = [p.name for p in (path, Path(f"{path}-wal"), Path(f"{path}-journal")) if p.exists()]
        if left:
            raise StoreError(f"{path}: 이미 있는 파일({', '.join(left)}) 때문에 새 store를 만들지 않음")
        with open_store(draft) as store:
            yield store
        if any(p.exists() and p.stat().st_size for p in side[:2]):  # closing moves every change into the file
            raise StoreError(f"{path}: 새 store를 파일 하나로 정리하지 못해 공개하지 않음")
        try:
            os.replace(draft, path)
        except OSError as exc:
            raise StoreError(f"{path}: 새 store를 공개하지 못함 ({type(exc).__name__})") from exc
    finally:
        try:
            for leftover in (draft, *side, lock_path_for(draft)):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass  # another name than the store's: never read
        finally:
            lock.release()
