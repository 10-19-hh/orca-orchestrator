"""Evidence for a manual retry of local checks. Never dispatch or probe a Worker here."""

from dataclasses import asdict
from pathlib import Path

from ..tasks.flow import check_context, plan_fingerprint
from ..tasks.handoff import EXECUTOR_LOCAL, AttemptState, RunEnd, last_attempts, read_attempts
from .cross_review import sha


def fingerprints(st, handoff, plan, task, registry) -> tuple[str | None, str | None]:
    """Bind retries to their session, and approval to the HANDOFF, plan and effective checks."""
    plan_path, results, repo = map(Path, (st.session.plan, st.session.results, st.session.repo))
    digest = plan_fingerprint(plan_path)
    if not digest or not st.attempt or not st.dispatch_id:
        return None, None
    inputs = []
    if registry is not None:
        context = check_context(registry, plan, plan_path, results, repo)
        for check in task.checks:
            cid = check.check_id
            if registry.get(cid) is None:
                continue
            definition = context.check_digest(task, check)
            source = context.source(cid)
            if not context.approved(cid) or not definition or not source or not source.digest:
                return None, None
            inputs.append([cid, definition, source.digest])
    target = sha([st.dispatch_id, st.orca_run, st.base_sha, asdict(handoff), digest, inputs])
    retry = sha([asdict(st.session), st.task, st.round, st.round_id, st.attempt, st.dispatch_id,
                 st.orca_run, st.base_sha, st.handoff_file, asdict(handoff), st.implementation,
                 st.review_rounds, digest, inputs])
    return retry, target


def previous(st, ledger, fingerprint):
    """Require the same timed-out check and positive evidence of the implementation's exit."""
    marker = st.verification_retry
    if not fingerprint or marker.get("inputs") != fingerprint:
        return None
    attempts, error = read_attempts(Path(st.session.results))
    local = last_attempts(attempts).get(st.task)
    if (error or not local or local.attempt_id != marker.get("attempt") or local.resolved
            or local.executor != EXECUTOR_LOCAL or local.state is not AttemptState.UNKNOWN
            or not local.last_run or local.last_run.end is not RunEnd.UNKNOWN
            or local.last_run.check != marker.get("check")):
        return None
    if ledger is not None:
        active = ledger.active()
        if len(active) != 1:
            return None
        run = active[0]
        if (run.id != st.attempt or run.task_id != st.task or run.state != "verifying"
                or run.dispatch_id != st.dispatch_id or run.orca_run != st.orca_run or not ledger.exit_proven(run)):
            return None
    else:
        worker = next((a for a in attempts if a.attempt_id == st.attempt), None)
        if (not worker or worker.task != st.task or not worker.resolved or not worker.last_run
                or worker.last_run.run_id != "dispatch:" + st.dispatch_id or worker.last_run.orca_run != st.orca_run):
            return None
    return local
