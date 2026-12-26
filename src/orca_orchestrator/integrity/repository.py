"""Read immutable Git objects and the actual worktree without invoking Git filters.

tasks.codebase.GitReader is deliberately text-only and limited to three commands.
Here we also need raw preimages, complete NUL records and independent index contents.
Never run a worktree diff, checkout, textconv, external diff or candidate Python.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..tasks.codebase import GIT_TIMEOUT_SECONDS
from .model import Change, Layer, Status, digest

SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_MAX_FILE = 16 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024
_MAX_FILES = 50_000
_COMMANDS = {"rev-parse", "ls-tree", "cat-file", "ls-files", "diff-tree"}


class Incomplete(Exception):
    """A fixed diagnostic, never a Git error message or candidate text."""

    def __init__(self, reason: str, path: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.path = path


@dataclass(frozen=True)
class File:
    mode: str
    data: bytes = field(repr=False)
    sha256: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "sha256", hashlib.sha256(self.data).hexdigest())


Tree = dict[str, File]
Entries = dict[str, tuple[str, str]]  # path -> mode, object id


def manifest(tree: Tree) -> str:
    return digest([(name, file.mode, file.sha256) for name, file in sorted(tree.items())])


def _matches_object(oid: str, kind: str, data: bytes | bytearray) -> bool:
    """Check Git's own object framing, separate from the report's SHA-256 identity."""
    h = hashlib.new("sha1" if len(oid) == 40 else "sha256", usedforsecurity=False)
    h.update(f"{kind} {len(data)}\0".encode("ascii"))
    h.update(data)
    return h.hexdigest() == oid


def _git_program(root: Path) -> str:
    # On Windows a bare executable name can search the current directory before PATH.
    # Do not let a checkout supply the program, even if its bin directory is on PATH.
    for folder in os.get_exec_path():
        path = Path(folder) / ("git.exe" if os.name == "nt" else "git")
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            program = path.resolve(strict=True)
            if not program.is_relative_to(root):
                return str(program)
    raise Incomplete("저장소 외부의 Git 실행 파일을 찾을 수 없음")


def valid_path(path: str) -> bool:
    return (isinstance(path, str) and "\\" not in path and ":" not in path
            and not any(ord(c) < 32 or ord(c) == 127 for c in path)
            and all(p.casefold() not in ("", ".", "..", ".git") for p in path.split("/"))
            and (os.name != "nt" or not any(p.endswith((".", " ")) or Path(p).is_reserved()
                                            for p in path.split("/"))))


def _records(raw: bytes) -> list[str]:
    if not raw:
        return []
    if not raw.endswith(b"\0") or raw.count(b"\0") > _MAX_FILES:
        raise Incomplete("Git 파일 목록이 잘렸거나 검사 한도를 초과함")
    try:
        return raw[:-1].decode("utf-8").split("\0")
    except UnicodeError:
        raise Incomplete("Git 파일 경로가 UTF-8이 아님") from None


def _entry(entries: Entries, path: str, mode: str, oid: str) -> None:
    if not valid_path(path) or path in entries or not SHA.fullmatch(oid):
        raise Incomplete("유효하지 않거나 중복된 Git 항목")
    if mode not in ("100644", "100755"):
        raise Incomplete("심볼릭 링크·하위 모듈 등 일반 파일이 아닌 항목", path)
    entries[path] = mode, oid


def _disk_file(repo: Path, name: str, indexed: File | None) -> File | None:
    """Reject links (including Windows junctions) in every path component before reading."""
    path = repo
    parts = name.split("/")
    for i, part in enumerate(parts):
        path = path / part
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:  # reparse point
            raise Incomplete("링크 또는 연결 지점을 통과하는 작업 파일", name)
        if i < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            return None  # a tracked directory has been replaced by a file
    if stat.S_ISDIR(info.st_mode) and indexed:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_FILE:
        raise Incomplete("일반 파일이 아니거나 파일 크기 한도를 초과함", name)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise Incomplete("읽는 동안 파일이 교체됨", name)
        data = stream.read(_MAX_FILE + 1)
    if len(data) != info.st_size:
        raise Incomplete("파일 크기를 확인할 수 없음", name)
    if os.name == "nt":
        mode = indexed.mode if indexed else "100644"
    else:
        mode = "100755" if info.st_mode & stat.S_IXUSR else "100644"
    return File(mode, data)


class Repository:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve(strict=True)
        self.program = _git_program(self.root)
        self._blobs: dict[str, bytes] = {}
        self._remaining = _MAX_TOTAL

    def _git(self, *args: str, data: bytes = b"") -> bytes:
        if args[0] not in _COMMANDS:
            raise Incomplete("허용하지 않은 Git 명령")
        # No inherited GIT_DIR, alternate index, injected config, authentication or terminal binding.
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1",
                   GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", LC_ALL="C")
        command = [self.program, "--no-optional-locks", "--no-replace-objects", "-c", "core.fsmonitor=false",
                   "-c", "core.untrackedCache=false", "-c", "protocol.allow=never", "-C", str(self.root), *args]
        try:
            result = subprocess.run(command, input=data, shell=False, capture_output=True,
                                    env=env, timeout=GIT_TIMEOUT_SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise Incomplete("Git 실행 실패 또는 시간 초과") from None
        if result.returncode or result.stderr:
            raise Incomplete(f"Git {args[0]} 비교 실패 또는 경고")
        return result.stdout

    def head(self) -> str:
        lines = self._git("rev-parse", "--is-inside-work-tree", "--show-prefix", "HEAD").decode("ascii").splitlines()
        if len(lines) != 3 or lines[:2] != ["true", ""] or not SHA.fullmatch(lines[2]):
            raise Incomplete("검사 경로가 Git 작업 트리 최상위가 아니거나 HEAD를 확인할 수 없음")
        return lines[2]

    def _files(self, entries: Entries) -> Tree:
        # Preflight sizes, then verify framing, names and bytes, including the index's staged-only blobs.
        ids = sorted({oid for _, oid in entries.values()} - self._blobs.keys())
        if ids:
            request = ("\n".join(ids) + "\n").encode("ascii")
            headers = self._git("cat-file", "--batch-check", data=request).splitlines()
            sizes = []
            for oid, raw in zip(ids, headers, strict=True):
                name, kind, length = raw.decode("ascii").split()
                if name != oid or kind != "blob" or not length.isdecimal() or int(length) > _MAX_FILE:
                    raise Incomplete("Git 객체 형식 또는 크기를 확인할 수 없음")
                sizes.append(int(length))
            self._remaining -= sum(sizes)
            if self._remaining < 0:
                raise Incomplete("Git 객체 검사 용량 초과")
            response = self._git("cat-file", "--batch", data=request)
            pos = 0
            for oid, header, size in zip(ids, headers, sizes, strict=True):
                start = pos + len(header) + 1
                end = start + size
                if response[pos:start] != header + b"\n" or response[end:end + 1] != b"\n":
                    raise Incomplete("Git 객체 응답이 불완전함")
                content = response[start:end]
                if not _matches_object(oid, "blob", content):
                    raise Incomplete("Git 파일과 객체 ID 불일치")
                self._blobs[oid] = content
                pos = end + 1
            if pos != len(response):
                raise Incomplete("Git 객체 응답 길이 불일치")
        return {name: File(mode, self._blobs[oid]) for name, (mode, oid) in entries.items()}

    def commit(self, sha: str) -> Tree:
        if not SHA.fullmatch(sha):
            raise Incomplete("전체 커밋 SHA 확인 실패")
        commit, root = self._git("rev-parse", f"{sha}^{{commit}}", f"{sha}^{{tree}}").decode("ascii").splitlines()
        if commit != sha or not SHA.fullmatch(root):
            raise Incomplete("커밋과 루트 트리 확인 실패")
        # A truncated ls-tree may still end on a complete NUL record. Rebuild each
        # directory's Git listing in its original order and check it against its ID.
        trees = {"": root}
        listings: dict[str, bytearray] = defaultdict(bytearray)
        entries: Entries = {}
        for record in _records(self._git("ls-tree", "-r", "-t", "-z", "--full-tree", sha)):
            meta, path = record.split("\t", 1)
            mode, kind, oid = meta.split()
            parent, _, name = path.rpartition("/")
            if parent not in trees or not valid_path(path) or not SHA.fullmatch(oid):
                raise Incomplete("Git 디렉터리 목록이 불완전함")
            listings[parent].extend(f"{mode.lstrip('0')} {name}\0".encode() + bytes.fromhex(oid))
            if kind == "tree" and mode == "040000" and path not in trees:
                trees[path] = oid
            elif kind == "blob":
                _entry(entries, path, mode, oid)
            else:
                raise Incomplete("지원하지 않는 Git 객체")
        if not all(_matches_object(oid, "tree", listings[path]) for path, oid in trees.items()):
            raise Incomplete("파일 목록과 Git 트리 ID 불일치")
        return self._files(entries)

    def renames(self, base: str, target: str) -> dict[str, str]:
        """Git similarity is only a pairing hint. File coverage comes from both complete trees."""
        raw = self._git("diff-tree", "-r", "--no-commit-id", "--no-ext-diff", "--no-textconv",
                        "--name-status", "-z", "--diff-filter=R", "-M50%", base, target, "--")
        tokens = _records(raw)
        out = {}
        for i in range(0, len(tokens), 3):
            status, old, new = tokens[i:i + 3]
            if not re.fullmatch(r"R\d{3}", status) or not valid_path(old) or not valid_path(new):
                raise Incomplete("이름 변경 정보가 불완전함")
            out[old] = new
        return out

    def live(self, watch_ignored: Callable[[str], bool]) -> tuple[Tree, Tree, str]:
        entries: Entries = {}
        for record in _records(self._git("ls-files", "--cached", "--stage", "-v", "-z")):
            meta, path = record.split("\t", 1)
            flag, mode, oid, stage = meta.split()
            if stage != "0" or flag != "H":
                raise Incomplete("충돌·sparse·assume-unchanged 인덱스는 판정할 수 없음")
            _entry(entries, path, mode, oid)
        index = self._files(entries)
        others = _records(self._git("ls-files", "--others", "--exclude-standard", "-z"))
        ignored = _records(self._git("ls-files", "--others", "--ignored", "--exclude-standard", "-z"))
        paths = [*index, *others, *(name for name in ignored if watch_ignored(name))]
        if (len(paths) > _MAX_FILES or len({os.path.normcase(p) for p in paths}) != len(paths)
                or not all(valid_path(p) for p in paths)):
            raise Incomplete("작업 파일 목록이 모호하거나 검사 한도를 초과함")
        working: Tree = {}
        raw = []
        remaining = _MAX_TOTAL
        for name in sorted(paths):
            ref = index.get(name)
            file = _disk_file(self.root, name, ref)
            if file is None:
                if not ref:
                    raise Incomplete("추적되지 않은 파일이 읽기 전에 사라짐", name)
                continue
            remaining -= len(file.data)
            if remaining < 0:
                raise Incomplete("작업 파일 검사 용량 초과")
            raw.append((name, file.mode, file.sha256))
            # A normal Windows checkout may expand LF. Bind the raw bytes even in this case.
            if (os.name == "nt" and ref and b"\0" not in file.data
                    and file.data == ref.data.replace(b"\n", b"\r\n")):
                file = ref
            working[name] = file
        return index, working, digest([manifest(index), raw])


def changes(before: Tree, after: Tree, layer: Layer, hints: dict[str, str] | None = None) -> list[Change]:
    removed, added = before.keys() - after.keys(), after.keys() - before.keys()
    result = [Change(layer, Status.MODIFIED, name) for name in before.keys() & after.keys()
              if before[name] != after[name]]

    def pair(old: str, new: str) -> None:
        if old in removed and new in added:
            result.append(Change(layer, Status.RENAMED, new, old, layer == Layer.WORKTREE))
            removed.remove(old)
            added.remove(new)

    for old, new in sorted((hints or {}).items()):
        pair(old, new)
    # The index and untracked files have no immutable commit pair. Only infer unique exact moves.
    sources: dict[str, list[str]] = defaultdict(list)
    destinations: dict[str, list[str]] = defaultdict(list)
    for old in removed:
        sources[before[old].sha256].append(old)
    for new in added:
        destinations[after[new].sha256].append(new)
    for key in sources.keys() & destinations.keys():
        if len(sources[key]) == len(destinations[key]) == 1:
            pair(sources[key][0], destinations[key][0])
    result.extend(Change(layer, Status.DELETED, name) for name in removed)
    result.extend(Change(layer, Status.ADDED, name, untracked=layer == Layer.WORKTREE) for name in added)
    return sorted(result, key=lambda c: c.path)
