"""Supervised automatic loop (MVP M1): pick a task, send it to an Orca Worker, wait for its HANDOFF
file, verify locally, then wait for the person's approval or send one remediation.

Modules: ``state`` (loop-state@1 JSON, single writer), ``gate`` (supervised dogfood mode),
``instructions`` (Worker task text), ``worker_handoff`` (worker-handoff@1 file the Worker leaves),
``engine`` (the step machine) and ``__main__`` (``python -m orca_orchestrator.loop``).
"""
