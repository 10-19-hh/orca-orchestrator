"""Runs one approved allowlist check as a process tree with bounded output (D6).

Kept apart from ``orca.runner`` on purpose: the built-in ``unit-tests`` check,
the Worker paths and the console keep the runners they had. Only checks from
a ``check-allowlist@1`` file run here.

* Windows: the process starts suspended, is put in a new Job Object that kills
  every member when closed, then resumes. Its descendants join the job.
* POSIX: the process starts in a new session; its process group is the tree.

On Windows, a process can also start outside the job (observed: a
Microsoft Store Python's children, e.g. a venv launcher, do not join it).
So the runner also follows descendants by parent process id on every poll:
it opens a handle on each process whose parent is a tracked member and that
started no earlier than that parent (a reused id is not mistaken for a
child), and kills and checks those too.

At a timeout, a stop request, or when the main process exits while
descendants are still alive, the whole job or group and every tracked
descendant are killed and the runner asks the operating system whether any is
left. That answer covers only what it could see: a process whose parent
exited between two polls, or that left the tree another way (a service, a
scheduled task), is not seen. So the caller always records such an end as
*not confirmed*; ``tree_empty`` is shown, never used to clear it.

Each output stream is read in chunks; only the last ``max_bytes`` bytes are
kept and ``truncated`` says whether anything was dropped.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from ..orca.runner import CommandLaunchError, CommandTimeout

DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024
POLL_SECONDS = 0.1
REAP_SECONDS = 5.0


@dataclass(frozen=True)
class TreeResult:
    argv: tuple[str, ...]
    exit_code: int
    stdout: str  # the last max_bytes of the stream
    stderr: str
    truncated: bool  # some output was dropped: what is kept may miss lines


class TreeEndUnknown(Exception):
    """The tree was killed; ``tree_empty`` is what the OS reported about its members afterwards."""

    reason = "ended"

    def __init__(self, message: str, tree_empty: bool | None) -> None:
        super().__init__(message)
        self.message = message
        self.tree_empty = tree_empty


class TreeTimeout(TreeEndUnknown, CommandTimeout):
    reason = "timeout"


class TreeStopped(TreeEndUnknown):
    reason = "stopped"


class TreeLeftover(TreeEndUnknown):
    """The main process exited but members of its tree were still running; they were killed."""

    reason = "leftover"


def tree_text(tree_empty: bool | None) -> str:
    if tree_empty is True:
        return "작업 그룹과 추적한 하위 프로세스 0개 확인 · 추적하지 못한 분리 프로세스는 확인 불가"
    if tree_empty is False:
        return "작업 그룹이나 추적한 하위 프로세스가 남아 있음"
    return "작업 그룹 종료 확인 불가"


# --- the process tree --------------------------------------------------------------


class _WindowsJob:
    CREATE_SUSPENDED = 0x00000004
    _KILL_ON_JOB_CLOSE = 0x00002000
    _EXTENDED_LIMITS = 9
    _BASIC_ACCOUNTING = 1
    _ACCESS = 0x0800 | 0x0100 | 0x0001 | 0x0400  # suspend/resume, set quota, terminate, query

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as wt

        self._ctypes = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32 = k32
        self._ntdll = ctypes.WinDLL("ntdll")
        k32.CreateJobObjectW.restype = wt.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
        k32.OpenProcess.restype = wt.HANDLE
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
        k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        self._ntdll.NtResumeProcess.argtypes = [wt.HANDLE]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class Accounting(ctypes.Structure):
            _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
                        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                        ("TotalPageFaultCount", wt.DWORD), ("TotalProcesses", wt.DWORD),
                        ("ActiveProcesses", wt.DWORD), ("TotalTerminatedProcesses", wt.DWORD)]

        self._Accounting = Accounting
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = self._KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, self._EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
            err = ctypes.get_last_error()
            k32.CloseHandle(job)
            raise OSError(err, "SetInformationJobObject failed")
        self._job = job

    def adopt(self, pid: int) -> None:
        """Puts the suspended process in the job, then lets it run. Raises OSError if either step fails."""

        k32 = self._k32
        handle = k32.OpenProcess(self._ACCESS, False, pid)
        if not handle:
            raise OSError(self._ctypes.get_last_error(), "OpenProcess failed")
        try:
            if not k32.AssignProcessToJobObject(self._job, handle):
                raise OSError(self._ctypes.get_last_error(), "AssignProcessToJobObject failed")
            status = self._ntdll.NtResumeProcess(handle)
            if status != 0:
                raise OSError(status, "NtResumeProcess failed")
        finally:
            k32.CloseHandle(handle)

    def active(self) -> int | None:
        info = self._Accounting()
        ok = self._k32.QueryInformationJobObject(self._job, self._BASIC_ACCOUNTING, self._ctypes.byref(info),
                                                 self._ctypes.sizeof(info), None)
        return int(info.ActiveProcesses) if ok else None

    def kill(self) -> None:
        self._k32.TerminateJobObject(self._job, 1)

    def close(self) -> None:
        if self._job:
            self._k32.CloseHandle(self._job)  # KILL_ON_JOB_CLOSE ends anything still in it
            self._job = None


class _Descendants:
    """Windows: the main process and every descendant seen by parent id, each held by an open handle."""

    _SNAPPROCESS = 0x2
    _ACCESS = 0x0001 | 0x00100000 | 0x1000  # terminate, synchronize, query limited information
    _WAIT_OBJECT_0 = 0
    _GONE = 87  # ERROR_INVALID_PARAMETER: no process with that id any more

    def __init__(self, pid: int) -> None:
        import ctypes
        from ctypes import wintypes as wt

        self._ctypes = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32 = k32

        class Entry(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                        ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260)]

        self._Entry = Entry
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
        k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
        k32.OpenProcess.restype = wt.HANDLE
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
        k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        k32.WaitForSingleObject.restype = wt.DWORD
        k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        self.members: dict[int, tuple[int, int]] = {}  # pid -> (handle, creation time)
        self.complete = True  # False once a snapshot or a child could not be read
        self._add(pid, None)

    def _created(self, handle: int) -> int | None:
        wt = self._ctypes.wintypes
        times = [wt.FILETIME() for _ in range(4)]
        if not self._k32.GetProcessTimes(handle, *(self._ctypes.byref(t) for t in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    def _add(self, pid: int, parent_created: int | None) -> None:
        handle = self._k32.OpenProcess(self._ACCESS, False, pid)
        if not handle:
            if self._ctypes.get_last_error() != self._GONE:  # e.g. access denied: it may still run
                self.complete = False
            return
        created = self._created(handle)
        if created is None or (parent_created is not None and created < parent_created):
            self._k32.CloseHandle(handle)  # an older process that reuses a parent's id is not a child
            if created is None:
                self.complete = False
            return
        self.members[pid] = (handle, created)

    def scan(self) -> None:
        k32 = self._k32
        snap = k32.CreateToolhelp32Snapshot(self._SNAPPROCESS, 0)
        if not snap or snap == self._ctypes.c_void_p(-1).value:
            self.complete = False
            return
        pairs: list[tuple[int, int]] = []
        try:
            entry = self._Entry()
            entry.dwSize = self._ctypes.sizeof(entry)
            ok = k32.Process32FirstW(snap, self._ctypes.byref(entry))
            while ok:
                pairs.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
                ok = k32.Process32NextW(snap, self._ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        grew = True
        while grew:  # a chain created between two polls is followed within one snapshot
            grew = False
            for pid, ppid in pairs:
                if pid not in self.members and ppid in self.members:
                    before = len(self.members)
                    self._add(pid, self.members[ppid][1])
                    grew = grew or len(self.members) > before

    def _running(self, handle: int) -> bool:
        return self._k32.WaitForSingleObject(handle, 0) != self._WAIT_OBJECT_0

    def alive(self) -> bool:
        return any(self._running(h) for h, _ in self.members.values())

    def kill(self) -> None:
        for handle, _ in self.members.values():
            if self._running(handle):
                self._k32.TerminateProcess(handle, 1)

    def close(self) -> None:
        for handle, _ in self.members.values():
            self._k32.CloseHandle(handle)
        self.members = {}


def _group_alive(pgid: int) -> bool | None:
    import signal  # noqa: F401  (POSIX only)

    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


class _Tree:
    """The OS handle on a started process and its descendants."""

    def __init__(self, proc: subprocess.Popen, job: _WindowsJob | None,
                 descendants: _Descendants | None = None) -> None:
        self.proc = proc
        self.job = job
        self.descendants = descendants

    def scan(self) -> None:
        if self.descendants is not None:
            self.descendants.scan()

    def members_alive(self) -> bool | None:
        if self.job is not None:
            self.scan()
            n = self.job.active()
            if n is None:
                return None
            if n > 0 or (self.descendants is not None and self.descendants.alive()):
                return True
            return False if self.descendants is not None and self.descendants.complete else None
        return _group_alive(self.proc.pid)

    def kill(self) -> bool | None:
        """Kills every member it can reach; returns whether none is left afterwards (None: unknown)."""

        try:
            if self.job is not None:
                self.scan()
                self.job.kill()
                if self.descendants is not None:
                    self.descendants.kill()
            else:
                import signal

                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        except OSError:
            pass
        try:
            self.proc.wait(timeout=REAP_SECONDS)
        except subprocess.TimeoutExpired:
            return False
        deadline = time.monotonic() + REAP_SECONDS
        while True:
            alive = self.members_alive()
            if alive is not True or time.monotonic() >= deadline:
                return None if alive is None else not alive
            if self.descendants is not None:
                self.descendants.kill()  # one started by a tracked member just before the kill
            time.sleep(POLL_SECONDS)

    def close(self) -> None:
        if self.job is not None:
            self.job.close()
        if self.descendants is not None:
            self.descendants.close()


def _start(args: list[str], cwd: str | None, env: Mapping[str, str] | None) -> _Tree:
    common = dict(shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  cwd=cwd, env=dict(env) if env is not None else None)
    if os.name == "nt":
        try:
            job = _WindowsJob()
        except OSError as exc:
            raise CommandLaunchError(f"프로세스 그룹을 만들 수 없어 실행하지 않음 ({exc})") from None
        try:
            proc = subprocess.Popen(args, creationflags=_WindowsJob.CREATE_SUSPENDED, **common)
        except (OSError, ValueError) as exc:
            job.close()
            raise CommandLaunchError(f"{type(exc).__name__}: {getattr(exc, 'strerror', None) or exc}") from None
        try:
            descendants = _Descendants(proc.pid)  # before it runs: it cannot have children yet
            job.adopt(proc.pid)
        except OSError as exc:
            proc.kill()
            proc.wait()
            job.close()
            raise CommandLaunchError(f"프로세스를 작업 그룹에 넣지 못해 실행하지 않음 ({exc})") from None
        return _Tree(proc, job, descendants)
    try:
        proc = subprocess.Popen(args, start_new_session=True, **common)
    except (OSError, ValueError) as exc:
        raise CommandLaunchError(f"{type(exc).__name__}: {getattr(exc, 'strerror', None) or exc}") from None
    return _Tree(proc, None)


class _Tail:
    """Reads a pipe to the end, keeping only the last ``limit`` bytes."""

    def __init__(self, pipe, limit: int) -> None:
        self.limit = limit
        self.chunks: deque[bytes] = deque()
        self.kept = 0
        self.total = 0
        self.thread = threading.Thread(target=self._drain, args=(pipe,), daemon=True)
        self.thread.start()

    def _drain(self, pipe) -> None:
        try:
            with pipe:
                while True:
                    chunk = pipe.read1(65536) if hasattr(pipe, "read1") else pipe.read(65536)
                    if not chunk:
                        return
                    self.total += len(chunk)
                    self.chunks.append(chunk)
                    self.kept += len(chunk)
                    while self.kept - len(self.chunks[0]) >= self.limit:
                        self.kept -= len(self.chunks.popleft())
        except (OSError, ValueError):
            return

    def text(self) -> tuple[str, bool]:
        data = b"".join(self.chunks)
        if len(data) > self.limit:
            data = data[-self.limit:]
        return data.decode("utf-8", errors="replace"), self.total > len(data)


class ProcessTreeRunner:
    """Runs one argv without a shell as a process tree, with a timeout, a stop request and bounded output."""

    reports_start = True

    def __init__(self, env: Mapping[str, str] | None = None, *, max_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                 stop: threading.Event | None = None, stop_error: Callable[[str], BaseException] | None = None,
                 on_pid: Callable[[int], None] | None = None) -> None:
        self._env = dict(env) if env is not None else None
        self.max_bytes = max_bytes
        self._stop = stop
        self._stop_error = stop_error
        self._on_pid = on_pid

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None,
            on_start: Callable[[int], None] | None = None) -> TreeResult:
        args = [str(a) for a in argv]
        if self._stop is not None and self._stop.is_set():
            raise CommandLaunchError("실행 전에 사용자가 중지함")
        tree = _start(args, cwd, self._env)
        proc = tree.proc
        outs = (_Tail(proc.stdout, self.max_bytes), _Tail(proc.stderr, self.max_bytes))
        deadline = time.monotonic() + timeout
        try:
            for report in (on_start, self._on_pid):
                if report is not None:
                    report(proc.pid)
            while proc.poll() is None:
                if self._stop is not None and self._stop.is_set():
                    empty = tree.kill()
                    message = f"사용자가 중지함 · {tree_text(empty)}"
                    if self._stop_error is not None:
                        raise self._stop_error(message)
                    raise TreeStopped(message, empty)
                if time.monotonic() >= deadline:
                    empty = tree.kill()
                    raise TreeTimeout(f"제한 시간 {timeout:g}초 초과 · {tree_text(empty)}", empty)
                tree.scan()
                time.sleep(POLL_SECONDS)
            if tree.members_alive() is not False:
                empty = tree.kill()
                raise TreeLeftover(f"주 프로세스는 끝났지만 하위 프로세스가 남아 있어 강제 종료함 · {tree_text(empty)}",
                                   empty)
            for out in outs:
                out.thread.join(timeout=REAP_SECONDS)
                if out.thread.is_alive():  # a pipe is still open: someone outside the tree holds it
                    raise TreeLeftover("출력 연결이 닫히지 않아 하위 프로세스 종료를 확인할 수 없음", None)
        except BaseException:
            if proc.poll() is None or tree.members_alive() is not False:
                tree.kill()
            raise
        finally:
            tree.close()
        (stdout, cut_out), (stderr, cut_err) = outs[0].text(), outs[1].text()
        return TreeResult(tuple(args), proc.returncode, stdout, stderr, cut_out or cut_err)
