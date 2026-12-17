"""The common Orca worker-start contract and its per-agent naming policy."""
from dataclasses import dataclass

from ..orca.workers import WorkerStartRequest
from ..tasks.worker_runs import worker_executor
from .worker_handoff import handoff_relpath


@dataclass(frozen=True)
class WorkerAdapter:
    agent: str

    @property
    def executor(self):
        return worker_executor(self.agent)

    def path(self, task_id, nonce, *, ordered):
        return handoff_relpath(task_id, f"{self.agent}-{nonce}" if ordered else nonce)

    def request(self, spec, title):
        return WorkerStartRequest(spec, self.agent, task_title=title[:120])


ADAPTERS = {agent: WorkerAdapter(agent) for agent in ("claude", "codex")}
