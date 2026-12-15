"""Schema of the SQLite store, one migration per version (PRAGMA user_version).

Each migration is a list of single SQL statements. The migrator runs them one by one
inside one BEGIN IMMEDIATE transaction together with ``PRAGMA user_version = N``, so a
version is either fully applied or not at all. Never edit a migration that has shipped:
add the next version instead.
"""

from __future__ import annotations

# Run states. A run in one of ACTIVE_RUN_STATES holds its task: at most one per task
# (partial UNIQUE index runs_one_active_per_task).
ACTIVE_RUN_STATES = ("dispatching", "running", "verifying", "approval_pending", "reconcile")
TERMINAL_RUN_STATES = ("succeeded", "failed", "blocked", "cancelled")

_NOW = "(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))"


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


_V1: tuple[str, ...] = (
    f"""
    CREATE TABLE requirements (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        title       TEXT NOT NULL,
        acceptance  TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL DEFAULT {_NOW}
    )
    """,
    f"""
    CREATE TABLE tasks (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        title       TEXT NOT NULL,
        spec_json   TEXT NOT NULL DEFAULT '{{}}' CHECK (json_valid(spec_json)),
        created_at  TEXT NOT NULL DEFAULT {_NOW},
        updated_at  TEXT NOT NULL DEFAULT {_NOW}
    )
    """,
    """
    CREATE TABLE task_deps (
        task_id     TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        depends_on  TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
        PRIMARY KEY (task_id, depends_on),
        CHECK (task_id <> depends_on)
    ) WITHOUT ROWID
    """,
    "CREATE INDEX task_deps_depends_on ON task_deps(depends_on)",
    f"""
    CREATE TABLE runs (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        task_id     TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
        attempt     INTEGER NOT NULL CHECK (attempt >= 1),
        state       TEXT NOT NULL CHECK (state IN {_in(ACTIVE_RUN_STATES + TERMINAL_RUN_STATES)}),
        worker      TEXT,
        base_sha    TEXT,
        head_sha    TEXT,
        started_at  TEXT NOT NULL DEFAULT {_NOW},
        ended_at    TEXT,
        UNIQUE (task_id, attempt)
    )
    """,
    f"""
    CREATE UNIQUE INDEX runs_one_active_per_task ON runs(task_id)
        WHERE state IN {_in(ACTIVE_RUN_STATES)}
    """,
    f"""
    CREATE TABLE run_events (
        id            INTEGER PRIMARY KEY,
        run_id        TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        seq           INTEGER NOT NULL CHECK (seq >= 1),
        kind          TEXT NOT NULL CHECK (length(kind) > 0),
        payload_json  TEXT NOT NULL DEFAULT '{{}}' CHECK (json_valid(payload_json)),
        created_at    TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (run_id, seq)
    )
    """,
    f"""
    CREATE TABLE usage_observations (
        id           INTEGER PRIMARY KEY,
        scope        TEXT NOT NULL CHECK (length(scope) > 0),
        run_id       TEXT REFERENCES runs(id) ON DELETE SET NULL,
        source       TEXT NOT NULL CHECK (length(source) > 0),
        metric       TEXT NOT NULL CHECK (length(metric) > 0),
        value        REAL NOT NULL,
        unit         TEXT NOT NULL,
        observed_at  TEXT NOT NULL,
        recorded_at  TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (scope, source, metric, observed_at)
    )
    """,
    "CREATE INDEX usage_observations_run ON usage_observations(run_id)",
    f"""
    CREATE TABLE reviews (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        reviewer    TEXT NOT NULL CHECK (length(reviewer) > 0),
        round       INTEGER NOT NULL DEFAULT 1 CHECK (round >= 1),
        verdict     TEXT NOT NULL CHECK (verdict IN ('pass', 'changes_requested', 'fail')),
        body        TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (run_id, reviewer, round)
    )
    """,
    f"""
    CREATE TABLE approvals (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        kind        TEXT NOT NULL CHECK (length(kind) > 0),
        decision    TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
        decided_by  TEXT NOT NULL CHECK (length(decided_by) > 0),
        note        TEXT NOT NULL DEFAULT '',
        decided_at  TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (run_id, kind)
    )
    """,
    f"""
    CREATE TABLE evidence (
        id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) > 0),
        run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        kind        TEXT NOT NULL CHECK (length(kind) > 0),
        location    TEXT NOT NULL CHECK (length(location) > 0),
        sha256      TEXT CHECK (sha256 IS NULL OR length(sha256) = 64),
        created_at  TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (run_id, kind, location)
    )
    """,
    f"""
    CREATE TABLE command_receipts (
        id              INTEGER PRIMARY KEY,
        scope           TEXT NOT NULL CHECK (length(scope) > 0),
        command_key     TEXT NOT NULL CHECK (length(command_key) > 0),
        payload_digest  TEXT NOT NULL CHECK (length(payload_digest) > 0),
        result_json     TEXT CHECK (result_json IS NULL OR json_valid(result_json)),
        created_at      TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE (scope, command_key)
    )
    """,
    # A receipt's identity and digest never change; only result_json may be filled in.
    """
    CREATE TRIGGER command_receipts_immutable
    BEFORE UPDATE OF scope, command_key, payload_digest ON command_receipts
    WHEN NEW.scope IS NOT OLD.scope
      OR NEW.command_key IS NOT OLD.command_key
      OR NEW.payload_digest IS NOT OLD.payload_digest
    BEGIN
        SELECT RAISE(ABORT, 'command_receipts: scope, command_key and payload_digest are immutable');
    END
    """,
)

# MIGRATIONS[n - 1] takes the database from version n - 1 to version n.
MIGRATIONS: tuple[tuple[str, ...], ...] = (_V1,)
SCHEMA_VERSION = len(MIGRATIONS)

TABLES = (
    "requirements",
    "tasks",
    "task_deps",
    "runs",
    "run_events",
    "usage_observations",
    "reviews",
    "approvals",
    "evidence",
    "command_receipts",
)
