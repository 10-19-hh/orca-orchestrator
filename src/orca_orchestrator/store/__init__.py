"""SQLite store (M3-1): schema, migrations and the single-writer rule. Standard library only.

M3-2: ``store.importer`` (``import_home``) copies a loop state folder and the session's JSON
records into the store; ``store.exporter`` (``export_store``) writes them back out. They are
submodules, not imported here, because they depend on the loop and task modules. M3-2-2:
when the loop state folder has ``store.db`` the loop keeps loop-state@1 in it
(``loop.state.StoreStateBackend``). M3-3: ``store.runs`` is the run state machine
(``TRANSITIONS``, ``RunLedger``), also a submodule, because it reads Orca's answers.
See docs/store.md and docs/loop-m3.md.
"""

from .errors import (
    PragmaCheckError,
    ReadOnlyStoreError,
    ReceiptConflictError,
    SchemaVersionError,
    StoreError,
    StoreIdentityError,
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
    "StoreIdentityError",
    "Transaction",
    "WriteOutsideTransactionError",
    "WriterLockedError",
    "lock_path_for",
    "open_store",
]
