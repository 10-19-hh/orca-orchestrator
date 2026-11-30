"""Workspace topology: which rooms, panes and agent sessions Orca and Git report, read-only.

Separate from ``snapshot@1`` (tasks, verification, review, recovery). Nothing in
this package sends input, starts or stops anything, or is used by the console.
"""

from .contract import UnsupportedTopologyVersion, cache_key, load_schema, require_v2
from .document import CAPABILITIES, topology_document
from .model import (
    TOPOLOGY_SCHEMA,
    Activity,
    Availability,
    Connection,
    EndEvidence,
    IdentityBasis,
    Intent,
    Lifecycle,
    Provider,
    Topology,
    WorkerLink,
)
from .parse import RawObservation, Reply, parse_observation
from .tracker import TopologyTracker, decide_intent

__all__ = [
    "CAPABILITIES", "TOPOLOGY_SCHEMA", "Activity", "Availability", "Connection", "EndEvidence", "IdentityBasis",
    "Intent", "Lifecycle", "Provider", "RawObservation", "Reply", "Topology", "TopologyTracker", "WorkerLink",
    "UnsupportedTopologyVersion", "cache_key", "decide_intent", "load_schema", "parse_observation", "require_v2",
    "topology_document",
]
