"""Exceptions of the SQLite store."""

from __future__ import annotations

from pathlib import Path


class StoreError(Exception):
    """The store cannot be opened or used as asked."""


class SchemaVersionError(StoreError):
    """The database has a schema version this code does not know (newer than it)."""

    def __init__(self, path: Path, found: int, supported: int):
        self.path = path
        self.found = found
        self.supported = supported
        super().__init__(
            f"{path}: schema version {found} is newer than this code supports ({supported}); "
            "refusing to open it (no writes). Update orca-orchestrator."
        )


class WriterLockedError(StoreError):
    """Another writer holds the database (single writer)."""

    def __init__(self, lock_path: Path, reason: str):
        self.lock_path = lock_path
        self.reason = reason
        super().__init__(
            f"the store already has a writer ({reason}); lock file {lock_path}. "
            "Close that writer first, or open the store read-only."
        )


class StoreIdentityError(StoreError):
    """The path does not name exactly one store file, or no longer names the one that was opened."""


class PragmaCheckError(StoreError):
    """A connection setting did not take effect when read back."""


class ReadOnlyStoreError(StoreError):
    """A write was attempted on a store opened read-only."""


class WriteOutsideTransactionError(StoreError):
    """A write was attempted outside Store.write() (BEGIN IMMEDIATE)."""


class ReceiptConflictError(StoreError):
    """The same (scope, command_key) was recorded with a different payload digest."""

    def __init__(self, scope: str, command_key: str, stored: str, given: str):
        self.scope = scope
        self.command_key = command_key
        self.stored_digest = stored
        self.given_digest = given
        super().__init__(
            f"command receipt ({scope!r}, {command_key!r}) already exists with payload digest "
            f"{stored!r}; refusing a different payload {given!r}"
        )
