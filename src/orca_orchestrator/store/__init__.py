"""SQLite store (M3-1): schema, migrations and the single-writer rule. Standard library only.

Nothing uses the store yet; the loop is wired to it in M3-2. See docs/store.md.
"""

from .errors import (
    PragmaCheckError,
    ReadOnlyStoreError,
    ReceiptConflictError,
    SchemaVersionError,
    StoreError,
    WriteOutsideTransactionError,
    WriterLockedError,
)
from .lock import LOCK_SUFFIX, lock_path_for
from .schema import ACTIVE_RUN_STATES, SCHEMA_VERSION, TABLES, TERMINAL_RUN_STATES
from .store import DEFAULT_BUSY_TIMEOUT_MS, CommandReceipt, Store, Transaction, open_store

__all__ = [
    "ACTIVE_RUN_STATES",
    "DEFAULT_BUSY_TIMEOUT_MS",
    "LOCK_SUFFIX",
    "SCHEMA_VERSION",
    "TABLES",
    "TERMINAL_RUN_STATES",
    "CommandReceipt",
    "PragmaCheckError",
    "ReadOnlyStoreError",
    "ReceiptConflictError",
    "SchemaVersionError",
    "Store",
    "StoreError",
    "Transaction",
    "WriteOutsideTransactionError",
    "WriterLockedError",
    "lock_path_for",
    "open_store",
]
