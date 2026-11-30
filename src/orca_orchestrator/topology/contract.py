"""What a consumer of ``topology@2`` documents needs: the schema, the version check and the cache key.

There is no conversion from ``topology@1``. Its documents lack the request order, the host-scope state and the
placement that v2 states, and two different meanings were published under that one name, so a v1 document cannot say
what a v2 document says. A v1 consumer keeps the files under ``tests/fixtures/topology_v1``; a live or recorded source
is observed again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import TOPOLOGY_SCHEMA

SCHEMA_FILE = Path(__file__).with_name("topology-v2.schema.json")


class UnsupportedTopologyVersion(ValueError):
    """The value is not a ``topology@2`` document. Its content is not echoed."""


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def require_v2(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("schema") != TOPOLOGY_SCHEMA:
        raise UnsupportedTopologyVersion(f"only {TOPOLOGY_SCHEMA} documents are supported (topology@1: not converted)")
    return doc


def cache_key(doc: Any) -> str:
    """Under which cached documents, seats and IDs may be reused: never across versions, modes or recordings."""

    doc = require_v2(doc)
    scope = doc["identity_namespace"]["scope"] or (doc["demo"] or {}).get("scenario") or "-"
    return "|".join((doc["schema"], doc["mode"], scope))


def is_projection(value: Any) -> bool:
    """Whether parsed JSON is a projected topology document (any version) or a list of them, not a raw capture."""

    first = value[0] if isinstance(value, list) and value else value
    return isinstance(first, dict) and str(first.get("schema", "")).startswith("orca-orchestrator/topology@")
