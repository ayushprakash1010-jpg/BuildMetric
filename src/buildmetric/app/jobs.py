"""The AI runs of the app, one at a time, in the background.

A run prepares a project (``ai/prepare.py``: proposals) or checks it before issue (``ai/check.py``:
doubts); a project has one run at a time, of either purpose. One worker thread does the steps of a
run and writes the run to the project after each, so a run shows its progress, survives a closed
browser, and goes on after a stop. The worker writes only the project's ``ai/`` records: the model
and the drawings change when a person accepts a proposal, never here.

- the day's limit, or a service that stays busy: the run waits (``waiting``, ``resume_at``) and
  goes on by itself while the app runs. Answers given before are kept and not asked for again.
  The day's limit is the key's: every other run queued (another block of an estimate) waits for
  it too, rather than spend a failed request finding it again;
- a person stops it, or withdraws the project's consent: it ends at the next request;
- the app was closed meanwhile: the run is shown as interrupted, and a person resumes it.

The thread ends when nothing is left to do.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from buildmetric.ai import check as checking
from buildmetric.ai.client import AIBusy, AIError, AIRefused, AIStopped, Client, DailyLimit
from buildmetric.ai.gateway import Gateway, NotAllowed
from buildmetric.ai.prepare import carry_out, in_order, plan_run
from buildmetric.ai.proposals import Run, RunPurpose, Step
from buildmetric.app.prepare import StoreBook, StoreProject
from buildmetric.app.store import ACTOR, NotFound, Store

#: Why a run of one purpose cannot start or go on while one of the other goes on.
_OTHER = {
    "prepare": "The AI is preparing this project: check it once that run has ended.",
    "check": "The AI is checking this project: prepare it once that check has ended.",
}
_LIMIT_WAIT = (
    "The day's free requests are used up (another run found it): it goes on by itself after."
)
#: After a busy service: wait this long, at most this many times in a run without an answer.
BUSY_WAIT = timedelta(minutes=10)
MAX_BUSY = 6


class RunConflict(RuntimeError):
    """A run of this project is going on already, or there is none to act on."""


@dataclass
class _Job:
    run: Run
    stop: threading.Event = field(default_factory=threading.Event)
    due: datetime | None = None
    busy: int = 0


def _page_size(project: StoreProject, step: Step) -> tuple[float, float] | None:
    if step.drawing is None or step.kind == "sheets":
        return None
    try:
        content = project.content(step.drawing)
    except NotFound:  # deleted meanwhile
        return None
    return content.width, content.height


class Runs:
    def __init__(
        self,
        store: Store,
        client: Callable[[], Client],
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        tier: Callable[[], str] = lambda: "free",
    ) -> None:
        self._store, self._client, self._now = store, client, now
        #: The key's plan as its owner declares it, read when a run starts.
        self._tier = tier
        self._changed = threading.Condition()
        self._jobs: dict[str, _Job] = {}  # by project, oldest first
        self._current: str | None = None
        self._thread: threading.Thread | None = None
        self._last: datetime | None = None
        #: The day's free requests are used up until then: no run asks before it.
        self._limit_until: datetime | None = None

    def _stamp(self) -> datetime:
        """The time a new run's id is made of, later than the last one's: the latest run is the
        one whose id sorts last, also for two runs started within the clock's resolution (an
        older id, stamped to the second only, still sorts first)."""
        with self._changed:
            now = self._now()
            if self._last is not None and now <= self._last:
                now = self._last + timedelta(microseconds=1)
            self._last = now
            return now

    # -- what the routes ask ---------------------------------------------------------------------

    def latest(self, pid: str, purpose: RunPurpose = "prepare") -> tuple[Run | None, bool]:
        """The project's latest run of this purpose, and whether this app is doing it (or will)."""
        with self._changed:
            job = self._jobs.get(pid)
            if job is not None and job.run.purpose == purpose:
                return job.run.model_copy(deep=True), True
        raw = self._store.ai_run(pid, purpose)
        return (None if raw is None else Run.model_validate(raw)), False

    def busy(self, pid: str) -> RunPurpose | None:
        """The purpose of the run this app is doing (or will) for the project, if any."""
        with self._changed:
            job = self._jobs.get(pid)
            return None if job is None else job.run.purpose

    def start(
        self,
        pid: str,
        by: str | None,
        purpose: RunPurpose = "prepare",
        basis: str | None = None,
        *,
        estimate: str | None = None,
        shared: list[str] | None = None,
    ) -> Run:
        """A new run of everything there is to read (or check) now; ``basis``: what the project
        was when a check began; ``estimate`` and ``shared``: started for an estimate's blocks,
        whose answers to the same questions are taken (``StoreBook``)."""
        client = self._client()
        project = StoreProject(self._store, pid)
        steps = checking.plan_check(project) if purpose == "check" else plan_run(project)
        if not steps:
            raise RunConflict(
                "There is nothing for the AI to check: add BOQ items, or drawings with notes or "
                "a plan applied to a level, first."
                if purpose == "check"
                else "There is nothing for the AI to read: upload drawings or a BOQ first (what "
                "the consultant memory proposes is not asked)."
            )
        run = Run(
            id=f"{self._stamp().strftime('%Y%m%dT%H%M%S%f')}-{secrets.token_hex(2)}",
            model=client.name,
            purpose=purpose,
            by=by,
            started=self._now(),
            steps=steps,
            basis=basis,
            estimate=estimate,
            shared=[p for p in shared or [] if p != pid],
        )
        return self._queue(pid, run)

    def resume(self, pid: str, purpose: RunPurpose = "prepare") -> Run:
        """Goes on with a run that was stopped, failed or interrupted: the steps not done yet."""
        self._client()  # a missing key is said now, not in the background
        with self._changed:
            waiting = self._jobs.get(pid)
            if waiting is not None:
                if waiting.run.purpose != purpose:
                    raise RunConflict(_OTHER[waiting.run.purpose])
                if pid == self._current:
                    raise RunConflict("The run is going on.")
                waiting.due, waiting.busy = None, 0
                self._limit_until = None  # a person asks again (a new key, a new day)
                self._changed.notify_all()
                return waiting.run.model_copy(deep=True)
        run, _ = self.latest(pid, purpose)
        if run is None:
            raise RunConflict("There is no run to resume.")
        for step in run.steps:
            if step.status in ("running", "failed"):
                step.status, step.message = "todo", ""
        if all(step.status != "todo" for step in run.steps):
            raise RunConflict("Every step of the run is done: start a new one.")
        run.ended = None
        return self._queue(pid, run)

    def stop(self, pid: str, why: str = "Stopped.") -> None:
        with self._changed:
            job = self._jobs.get(pid)
            if job is not None:
                job.stop.set()
                if pid != self._current:  # else the worker ends it, at its next request
                    del self._jobs[pid]
                    self._end(pid, job.run, "stopped", why)
                self._changed.notify_all()

    def wait(self, pid: str, seconds: float = 30.0) -> bool:
        """Until the project's run has ended or waits for the service (for the tests)."""
        end = time.monotonic() + seconds
        with self._changed:
            while True:
                job = self._jobs.get(pid)
                if job is None or (job.run.status == "waiting" and pid != self._current):
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._changed.wait(left)

    # -- the worker --------------------------------------------------------------------------------

    def _queue(self, pid: str, run: Run) -> Run:
        with self._changed:
            if pid in self._jobs:
                going = self._jobs[pid].run.purpose
                raise RunConflict(
                    "A run of this project is going on." if going == run.purpose else _OTHER[going]
                )
            run.status, run.message, run.resume_at = "queued", "", None
            job = _Job(run)
            if self._limit_until is not None and self._limit_until > self._now():
                job.due = self._limit_until
                run.status, run.resume_at = "waiting", self._limit_until
                run.message = _LIMIT_WAIT
            self._store.save_ai_run(pid, run.model_dump(mode="json"))
            self._jobs[pid] = job
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="ai-runs", daemon=True)
                self._thread.start()
            self._changed.notify_all()
            return run.model_copy(deep=True)

    def _work(self) -> None:
        while True:
            with self._changed:
                self._current = None
                for stopped in [p for p, j in self._jobs.items() if j.stop.is_set()]:
                    with contextlib.suppress(NotFound, OSError):
                        self._end(stopped, self._jobs[stopped].run, "stopped", "Stopped.")
                    del self._jobs[stopped]
                self._changed.notify_all()
                while (pid := self._next()) is None:
                    if not self._jobs:
                        self._thread = None
                        return
                    self._changed.wait(30.0)  # a waiting run may be due
                self._current = pid
                job = self._jobs[pid]
            ACTOR.set(job.run.by)
            try:
                self._do(pid, job)
            except NotFound:  # the project is gone
                self._drop(pid)
            except Exception as exc:  # the worker must outlive any one run
                with contextlib.suppress(NotFound, OSError):
                    self._end(pid, job.run, "failed", f"The run failed ({type(exc).__name__}).")
                self._drop(pid)

    def _next(self) -> str | None:
        now = self._now()
        return next((p for p, j in self._jobs.items() if j.due is None or j.due <= now), None)

    def _drop(self, pid: str) -> None:
        with self._changed:
            self._jobs.pop(pid, None)

    def _do(self, pid: str, job: _Job) -> None:
        run = job.run
        project = StoreProject(self._store, pid)
        try:
            book = StoreBook(self._store, pid, run.shared)
            gateway = Gateway(self._client(), book, stop=job.stop, tier=self._tier())
        except AIError as exc:
            self._end(pid, run, "failed", f"{exc}.")
            self._drop(pid)
            return
        self._set(pid, job, status="running", message="", resume_at=None)
        for step in run.steps:
            if step.status != "todo":
                continue
            if job.stop.is_set():
                self._end(pid, run, "stopped", "Stopped.")
                self._drop(pid)
                return
            with self._changed:
                step.status = "running"
            self._save(pid, run)
            ended: tuple[str, str] | None = None
            try:
                if run.purpose == "check":
                    done = checking.carry_out(step, project, gateway)
                else:
                    done = carry_out(step, project, gateway, run.proposals)
                size = _page_size(project, step)
            except (AIStopped, NotAllowed) as exc:
                ended = ("stopped", "Stopped." if isinstance(exc, AIStopped) else f"{exc}.")
            except AIRefused as exc:
                ended = ("failed", f"{exc}.")
            except DailyLimit as exc:
                self._wait_for(pid, job, step, exc.until, f"{exc}.")
                self._limit_reached(pid, exc.until)
                return
            except AIBusy as exc:
                job.busy += 1
                if job.busy < MAX_BUSY:
                    self._wait_for(pid, job, step, self._now() + BUSY_WAIT, f"{exc}.")
                    return
                ended = ("stopped", f"{exc}, {MAX_BUSY} times in a row: resume it later.")
            except AIError as exc:
                with self._changed:
                    step.status, step.message = "failed", f"{exc}."
            except NotFound:
                if pid not in {m["id"] for m in self._store.list_projects()}:
                    raise
                with self._changed:
                    step.status, step.message = "failed", "The drawing was deleted meanwhile."
            except (ValueError, RuntimeError, LookupError, OSError) as exc:
                with self._changed:
                    step.status = "failed"
                    step.message = f"The page could not be read ({type(exc).__name__})."
            else:
                job.busy = 0
                with self._changed:
                    step.status = "done" if step.questions else "nothing_to_ask"
                    step.message, step.unread = done.message or step.message, done.unread
                    have = {p.key for p in run.proposals}
                    new = [p for p in done.proposals if p.key not in have]
                    run.proposals = in_order([*run.proposals, *new])
                    seen = {d.key for d in run.doubts}
                    run.doubts += [d for d in done.doubts if d.key not in seen]
                    if step.drawing and size:
                        run.pages[step.drawing] = size
            if ended is not None:
                with self._changed:
                    step.status = "todo"
                self._end(pid, run, *ended)
                self._drop(pid)
                return
            self._save(pid, run)
        failed = sum(1 for step in run.steps if step.status == "failed")
        self._end(pid, run, "done", f"{failed} step(s) failed: resume it." if failed else "")
        self._drop(pid)

    def _wait_for(self, pid: str, job: _Job, step: Step, until: datetime, why: str) -> None:
        """The run goes on at ``until``; one stopped meanwhile is ended by the worker's loop."""
        with self._changed:
            step.status, job.due = "todo", until
        self._set(pid, job, status="waiting", message=why, resume_at=until)

    def _limit_reached(self, pid: str, until: datetime) -> None:
        """Every other run queued waits for the day's limit too: one request found it."""
        with self._changed:
            self._limit_until = until
            others = [
                (p, j) for p, j in self._jobs.items() if p != pid and (j.due or until) <= until
            ]
            for _, other in others:
                other.due = until
        for p, other in others:
            with contextlib.suppress(NotFound, OSError):
                self._set(p, other, status="waiting", message=_LIMIT_WAIT, resume_at=until)

    def _set(self, pid: str, job: _Job, **fields: object) -> None:
        with self._changed:
            for name, value in fields.items():
                setattr(job.run, name, value)
        self._save(pid, job.run)

    def _end(self, pid: str, run: Run, status: str, message: str) -> None:
        with self._changed:
            run.status, run.message = status, message  # type: ignore[assignment]
            run.resume_at, run.ended = None, self._now()
        self._save(pid, run)
        if run.purpose == "check":
            self._store.audit(pid, f"AI check {status}", f"{len(run.doubts)} doubt(s)")
        else:
            self._store.audit(pid, f"AI run {status}", f"{len(run.proposals)} proposal(s)")

    def _save(self, pid: str, run: Run) -> None:
        with self._changed:
            data = run.model_dump(mode="json")
        self._store.save_ai_run(pid, data)
