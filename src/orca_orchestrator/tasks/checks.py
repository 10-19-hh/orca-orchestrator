"""User-approved local checks beyond the built-in ``unit-tests`` (D6, alternative B).

A ``check-allowlist@1`` file, given with ``--checks``, lists the extra checks
a person allows. The plan (``task-plan@1``) still only names check IDs; its
``command`` text is never run. Without ``--checks`` nothing here is used and
every judgment, digest and file stays as it was.

**Who may run what.** Listing a check is not permission to run it. Each check
runs only while a person's approval record (``<allowlist>.check-approval.json``,
written by ``python -m orca_orchestrator.checks --approve`` after typed
confirmation) names the check with the same definition digest and the same
executable content digest. Editing the entry or replacing the executable
needs a new approval. The plan cannot create or change approvals. The record
is a plain file: a process that can write it can forge it. It is evidence of
a decision, not a security boundary, wherever the file is placed.

**What a result was verified against.** For an allowlist check the result's
``check_digest`` is the *effective* digest: the plan's check digest, the
canonical entry, and the execution environment identity (executable path
and content; for ``{python}`` its version and base prefix; the name and a
hash of every environment variable passed; content of argv files; declared
``environment_inputs`` such as an installed-dependency manifest). Raw
environment values are never stored. Its ``source_digest`` covers:

* ``scope: global`` (default): every file Git lists as tracked or untracked
  and not ignored, hidden files included, caches and tool files excluded.
* ``scope: scoped`` (``role: local`` only): the files Git lists under the
  declared ``inputs`` and ``shared_inputs``. The declaration is the person's
  claim; nothing here proves it is complete. A missing, empty or aliased
  input path, a symbolic link or junction, or a submodule makes the state
  unknown and the result cannot count.

Ignored files (installed dependencies, build output, local settings) are in
neither digest unless declared in ``environment_inputs``.

**Final approval.** A local or scoped pass is never a global pass. When the
plan uses a scoped check, the allowlist must name ``required_global`` checks
(``role: global``); each must be in the plan and currently passed for the
review to be approvable. The built-in ``unit-tests`` digest covers only the
Python scope and never counts as a global check here.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..orca.dispatch import AUTH_ENV_NAMES
from .codebase import CACHE_DIRS, CACHE_SUFFIXES, GitError, GitReader, SourceState
from .contract import CHECK_DIGEST_LENGTH, Check, Outcome, PlanFormatError, Task, TaskPlan, _repo_path, check_digest
from .locks import exclusive
from .paths import is_tool_file_name

ALLOWLIST_SCHEMA = "orca-orchestrator/check-allowlist@1"
APPROVAL_SCHEMA = "orca-orchestrator/check-approval@1"
BUILTIN_CHECK = "unit-tests"
PYTHON_TOKEN = "{python}"  # the only executable token: the interpreter running Orca (sys.executable)

ROLES = ("local", "global")
SCOPES = ("global", "scoped")
KINDS = ("test", "typecheck", "lint", "build")
PARSERS = ("unittest", "count", "exit_code")
DEFAULT_TIMEOUT = 600.0
MAX_TIMEOUT = 86400.0
DEFAULT_MAX_OUTPUT = 1024 * 1024
MAX_OUTPUT = 16 * 1024 * 1024
SUMMARY_LIMIT = 160

# Shells and script hosts: refused as argv[0] whatever their arguments.
SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "cmd", "command", "powershell",
                         "pwsh", "wsl", "wscript", "cscript", "mshta", "env", "busybox", "start", "sudo", "doas",
                         "runas", "xargs", "nohup", "setsid", "script"})
# Run through a shell by the operating system on Windows, or are scripts for one.
SCRIPT_SUFFIXES = (".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".sh", ".hta",
                   ".lnk", ".url", ".scr", ".pif")
# Passed to the check when present: what programs need to start. Values are hashed into the identity.
BASE_ENV_NAMES = (
    ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA",
     "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES",
     "COMMONPROGRAMFILES(X86)", "PATHEXT", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "PATH")
    if os.name == "nt" else ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME")
)
# Never passed or set: credentials, the Orca terminal binding, and variables that inject code or libraries.
DENIED_ENV = frozenset({n for names in AUTH_ENV_NAMES.values() for n in names} | {
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "ORCA_TERMINAL_HANDLE",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "NODE_OPTIONS", "NODE_PATH", "PYTHONSTARTUP", "PYTHONPATH",
    "PYTHONHOME", "PYTHONINSPECT", "PYTHONUSERBASE", "PERL5OPT", "PERL5LIB", "RUBYOPT", "BASH_ENV", "ENV",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "COMSPEC", "PATHEXT",
})
DENIED_ENV_PREFIXES = ("DYLD_", "LD_")
SENSITIVE_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)
PATH_ENV = frozenset({"PYTHONPATH", "NODE_PATH"})  # only through env_paths, as repository paths
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_REPARSE_POINT = 0x400


class CheckConfigError(Exception):
    """The allowlist or approval file cannot be used. Nothing ran."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest16(payload: object) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return _sha(text.encode("utf-8"))[:CHECK_DIGEST_LENGTH]


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- the allowlist -------------------------------------------------------------------


@dataclass(frozen=True)
class CheckSpec:
    check_id: str
    label: str
    role: str
    kind: str
    argv: tuple[str, ...]
    cwd: str
    parser: str
    count_pattern: str | None
    timeout: float
    max_output_bytes: int
    env_allow: tuple[str, ...]
    env_set: tuple[tuple[str, str], ...]
    env_paths: tuple[tuple[str, tuple[str, ...]], ...]
    scope: str
    inputs: tuple[str, ...]
    shared_inputs: tuple[str, ...]
    environment_inputs: tuple[str, ...]
    canonical: str  # the entry as canonical JSON: what a person approves

    @property
    def definition_digest(self) -> str:
        return _sha(self.canonical.encode("utf-8"))

    @property
    def uses_python(self) -> bool:
        return self.argv[0] == PYTHON_TOKEN

    @property
    def display(self) -> str:
        """For results and shared screens: the program's file name, never its local folder."""

        program = "python" if self.uses_python else Path(self.argv[0]).name
        text = " ".join((program, *self.argv[1:]))
        return text if len(text) <= 120 else text[:117] + "..."

    def argv_text(self, executable: str | None = None) -> str:
        """The exact argument list that runs, for the local confirmation dialog."""

        args = [executable or self.argv[0], *self.argv[1:]]
        if os.name == "nt":
            import subprocess

            return subprocess.list2cmdline(args)
        import shlex

        return shlex.join(args)

    @property
    def declared_inputs(self) -> tuple[str, ...]:
        return (*self.inputs, *self.shared_inputs)


@dataclass(frozen=True)
class CheckRegistry:
    path: Path
    checks: Mapping[str, CheckSpec]
    required_global: tuple[str, ...] = ()

    @property
    def approval_path(self) -> Path:
        return approval_record_path(self.path)

    def own_files(self) -> tuple[Path, ...]:
        """Read by the tool, not by checks: left out of every source digest (each entry is in its check digest)."""

        return (self.path, self.approval_path, self.approval_path.with_name(self.approval_path.name + ".lock"))

    def get(self, check_id: str) -> CheckSpec | None:
        return self.checks.get(check_id)


def approval_record_path(allowlist: Path) -> Path:
    allowlist = Path(allowlist)
    stem = allowlist.stem if allowlist.suffix == ".json" else allowlist.name
    return allowlist.with_name(stem + ".check-approval.json")


def _obj(value: Any, where: str, required: tuple[str, ...], optional: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise CheckConfigError(f"{where}: 객체가 아님")
    for key in required:
        if key not in value:
            raise CheckConfigError(f"{where}: 필수 필드 '{key}' 없음")
    for key in value:
        if key not in required and key not in optional:
            raise CheckConfigError(f"{where}: 알 수 없는 필드 '{key}'")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise CheckConfigError(f"{where}: 앞뒤 공백 없는 비어 있지 않은 문자열이 아님")
    if _CONTROL.search(value):
        raise CheckConfigError(f"{where}: 제어 문자를 쓸 수 없음")
    return value


def _choice(value: Any, where: str, options: tuple[str, ...]) -> str:
    if value not in options:
        raise CheckConfigError(f"{where}: {', '.join(options)} 중 하나가 아님")
    return value


def _paths(value: Any, where: str, allow_root: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise CheckConfigError(f"{where}: 목록이 아님")
    out = []
    for i, item in enumerate(value):
        text = _text(item, f"{where}[{i}]")
        if not (allow_root and text == "."):
            try:
                text = _repo_path(text, f"{where}[{i}]").rstrip("/")
            except PlanFormatError as exc:
                raise CheckConfigError(str(exc)) from None
        if text in out:
            raise CheckConfigError(f"{where}[{i}]: 중복 경로 '{text}'")
        out.append(text)
    return tuple(out)


def denied_env_name(name: str) -> bool:
    upper = name.upper()
    return (upper in DENIED_ENV or upper.startswith(DENIED_ENV_PREFIXES) or bool(SENSITIVE_ENV.search(name)))


def _env_name(value: Any, where: str) -> str:
    name = _text(value, where)
    if not _ENV_NAME.fullmatch(name):
        raise CheckConfigError(f"{where}: 환경변수 이름이 아님")
    if denied_env_name(name):
        raise CheckConfigError(f"{where}: 인증·실행 주입 위험이 있는 환경변수 {name}은(는) 허용하지 않음")
    return name


def _is_absolute(text: str) -> bool:
    if os.name == "nt":
        return bool(re.match(r"[A-Za-z]:[\\/]", text))
    return text.startswith("/")


def _program(argv0: str) -> None:
    if argv0 == PYTHON_TOKEN:
        return
    if "$" in argv0 or "%" in argv0 or "{" in argv0 or "}" in argv0:
        raise CheckConfigError(f"argv[0]: 환경변수·토큰 확장은 지원하지 않음 (허용 토큰은 {PYTHON_TOKEN}뿐, 그 밖은 절대 경로)")
    if argv0.startswith(("\\\\", "//")):
        raise CheckConfigError("argv[0]: 네트워크 경로의 실행 파일은 허용하지 않음")
    if not _is_absolute(argv0):
        raise CheckConfigError(f"argv[0]: {PYTHON_TOKEN} 또는 실행 파일의 절대 경로여야 함 (PATH 검색 없음)")
    name = Path(argv0).name.lower()
    if name.endswith(SCRIPT_SUFFIXES):
        raise CheckConfigError(f"argv[0]: 셸이 해석하는 스크립트({Path(argv0).suffix})는 실행하지 않음")
    stem = name[:-4] if name.endswith((".exe", ".com")) else name
    if stem in SHELL_NAMES:
        raise CheckConfigError(f"argv[0]: 셸·명령 실행기({Path(argv0).name})는 허용하지 않음")


def _canonical(raw: dict) -> str:
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_CHECK_FIELDS = ("id", "label", "role", "kind", "argv", "parser")
_CHECK_OPTIONAL = ("cwd", "count_pattern", "timeout", "max_output_bytes", "env_allow", "env_set", "env_paths",
                   "scope", "inputs", "shared_inputs", "environment_inputs")


def parse_check(raw: Any, where: str) -> CheckSpec:
    raw = _obj(raw, where, _CHECK_FIELDS, _CHECK_OPTIONAL)
    check_id = _text(raw["id"], f"{where}.id")
    if check_id == BUILTIN_CHECK:
        raise CheckConfigError(f"{where}.id: 내장 검증 조건 {BUILTIN_CHECK}은(는) 다시 정의할 수 없음 (새 ID 사용)")
    role = _choice(raw["role"], f"{where}.role", ROLES)
    kind = _choice(raw["kind"], f"{where}.kind", KINDS)
    parser = _choice(raw["parser"], f"{where}.parser", PARSERS)
    if kind == "test" and parser == "exit_code":
        raise CheckConfigError(f"{where}.parser: kind test는 테스트 수를 확인하는 unittest 또는 count여야 함")
    if kind != "test" and parser != "exit_code":
        raise CheckConfigError(f"{where}.parser: kind {kind}는 exit_code여야 함")
    pattern = raw.get("count_pattern")
    if parser == "count":
        pattern = _text(pattern, f"{where}.count_pattern") if pattern is not None else None
        if pattern is None:
            raise CheckConfigError(f"{where}.count_pattern: parser count에는 테스트 수를 잡는 정규식이 필요함")
        try:
            groups = re.compile(pattern).groups
        except re.error as exc:
            raise CheckConfigError(f"{where}.count_pattern: 정규식 오류 ({exc})") from None
        if groups != 1:
            raise CheckConfigError(f"{where}.count_pattern: 테스트 수를 잡는 그룹이 정확히 하나여야 함")
    elif pattern is not None:
        raise CheckConfigError(f"{where}.count_pattern: parser count에서만 씀")

    argv_raw = raw["argv"]
    if not isinstance(argv_raw, list) or not argv_raw:
        raise CheckConfigError(f"{where}.argv: 비어 있지 않은 목록이 아님")
    argv = []
    for i, arg in enumerate(argv_raw):
        if not isinstance(arg, str) or (i == 0 and not arg):
            raise CheckConfigError(f"{where}.argv[{i}]: 문자열이 아님")
        if _CONTROL.search(arg):
            raise CheckConfigError(f"{where}.argv[{i}]: 제어 문자·NUL을 쓸 수 없음")
        argv.append(arg)
    try:
        _program(argv[0])
    except CheckConfigError as exc:
        raise CheckConfigError(f"{where}.{exc.message}") from None

    cwd = raw.get("cwd", ".")
    cwd = _paths([cwd], f"{where}.cwd", allow_root=True)[0]
    timeout = raw.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= MAX_TIMEOUT:
        raise CheckConfigError(f"{where}.timeout: 0보다 크고 {MAX_TIMEOUT:g} 이하인 초 단위 숫자가 아님")
    max_out = raw.get("max_output_bytes", DEFAULT_MAX_OUTPUT)
    if isinstance(max_out, bool) or not isinstance(max_out, int) or not 1024 <= max_out <= MAX_OUTPUT:
        raise CheckConfigError(f"{where}.max_output_bytes: 1024 이상 {MAX_OUTPUT} 이하 정수가 아님")

    env_allow_raw = raw.get("env_allow", [])
    if not isinstance(env_allow_raw, list):
        raise CheckConfigError(f"{where}.env_allow: 목록이 아님")
    env_allow = tuple(_env_name(n, f"{where}.env_allow[{i}]") for i, n in enumerate(env_allow_raw))
    env_set_raw = raw.get("env_set", {})
    if not isinstance(env_set_raw, dict):
        raise CheckConfigError(f"{where}.env_set: 객체가 아님")
    env_set = []
    for name, value in sorted(env_set_raw.items()):
        _env_name(name, f"{where}.env_set.{name}")
        if not isinstance(value, str) or "\0" in value:
            raise CheckConfigError(f"{where}.env_set.{name}: 문자열이 아님")
        env_set.append((name, value))
    env_paths_raw = raw.get("env_paths", {})
    if not isinstance(env_paths_raw, dict):
        raise CheckConfigError(f"{where}.env_paths: 객체가 아님")
    env_paths = []
    for name, value in sorted(env_paths_raw.items()):
        if name not in PATH_ENV:
            raise CheckConfigError(f"{where}.env_paths.{name}: {', '.join(sorted(PATH_ENV))}만 지정할 수 있음")
        env_paths.append((name, _paths(value, f"{where}.env_paths.{name}", allow_root=True)))
    names = [*env_allow, *(n for n, _ in env_set), *(n for n, _ in env_paths)]
    dup = next((n for n in names if names.count(n) > 1), None)
    if dup:
        raise CheckConfigError(f"{where}: 환경변수 {dup}이(가) 여러 번 지정됨")

    scope = _choice(raw.get("scope", "global"), f"{where}.scope", SCOPES)
    inputs = _paths(raw.get("inputs", []), f"{where}.inputs")
    shared = _paths(raw.get("shared_inputs", []), f"{where}.shared_inputs")
    env_inputs = _paths(raw.get("environment_inputs", []), f"{where}.environment_inputs")
    if role == "global" and scope != "global":
        raise CheckConfigError(f"{where}.scope: role global 검증은 scoped로 둘 수 없음")
    if scope == "global" and (inputs or shared):
        raise CheckConfigError(f"{where}.inputs: scope global은 저장소 전체를 쓰므로 inputs·shared_inputs를 두지 않음")
    if scope == "scoped":
        if not inputs or not shared:
            raise CheckConfigError(f"{where}: scope scoped는 inputs와 shared_inputs(설정·lockfile·스크립트)를 모두 선언해야 함")
        overlap = set(inputs) & set(shared)
        if overlap:
            raise CheckConfigError(f"{where}: inputs와 shared_inputs에 같은 경로 {sorted(overlap)[0]}")
        for i, arg in enumerate(argv[1:], 1):
            if _is_absolute(arg) or arg.startswith(("\\\\", "//")) or ".." in re.split(r"[\\/]", arg):
                raise CheckConfigError(
                    f"{where}.argv[{i}]: scoped 검증은 선언한 입력 밖을 가리킬 수 있는 절대 경로·'..'를 인자로 쓸 수 없음")
    return CheckSpec(check_id, _text(raw["label"], f"{where}.label"), role, kind, tuple(argv), cwd, parser, pattern,
                     float(timeout), max_out, env_allow, tuple(env_set), tuple(env_paths), scope, inputs, shared,
                     env_inputs, _canonical(raw))


def parse_registry(data: Any, path: Path) -> CheckRegistry:
    data = _obj(data, "$", ("schema", "checks"), ("required_global",))
    if data["schema"] != ALLOWLIST_SCHEMA:
        raise CheckConfigError(f"$.schema: '{ALLOWLIST_SCHEMA}'가 아님")
    raw = data["checks"]
    if not isinstance(raw, list) or not raw:
        raise CheckConfigError("checks: 비어 있지 않은 목록이 아님")
    checks: dict[str, CheckSpec] = {}
    for i, entry in enumerate(raw):
        spec = parse_check(entry, f"checks[{i}]")
        if spec.check_id in checks:
            raise CheckConfigError(f"checks[{i}].id: 중복 ID '{spec.check_id}'")
        checks[spec.check_id] = spec
    required_raw = data.get("required_global", [])
    if not isinstance(required_raw, list):
        raise CheckConfigError("required_global: 목록이 아님")
    required = []
    for i, rid in enumerate(required_raw):
        rid = _text(rid, f"required_global[{i}]")
        spec = checks.get(rid)
        if spec is None:
            raise CheckConfigError(f"required_global[{i}]: 목록에 없는 검증 조건 '{rid}'")
        if spec.role != "global":
            raise CheckConfigError(f"required_global[{i}]: '{rid}'은(는) role global이 아님")
        if rid in required:
            raise CheckConfigError(f"required_global[{i}]: 중복 '{rid}'")
        required.append(rid)
    return CheckRegistry(Path(path), checks, tuple(required))


def load_registry(path: str | Path) -> CheckRegistry:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise CheckConfigError(f"검증 명령 목록 파일을 읽을 수 없음 ({path.name})") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CheckConfigError(f"검증 명령 목록의 JSON 형식 오류 ({path.name} {exc.lineno}행)") from None
    try:
        return parse_registry(data, path)
    except CheckConfigError as exc:
        raise CheckConfigError(f"검증 명령 목록 형식 오류 ({path.name}): {exc.message}") from None


# --- executable and environment identity ----------------------------------------------


def _readable(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.read(1)
        return path.is_file()
    except OSError:
        return False


def interpreter() -> tuple[Path | None, tuple[Path, ...]]:
    """The file ``{python}`` runs, and the files that make up that interpreter.

    A Microsoft Store install exposes ``sys.executable`` as an app execution
    alias that cannot be read; its package's ``python.exe`` (under
    ``sys.base_prefix``) is then both hashed and run, so what was hashed is what runs.
    """

    exe = Path(sys.executable) if sys.executable else None
    base = Path(sys.base_prefix)
    run = exe if exe is not None and _readable(exe) else None
    if run is None and os.name == "nt":
        candidate = base / (exe.name if exe is not None else "python.exe")
        run = candidate if _readable(candidate) else None
    if run is None:
        return None, ()
    parts = [run]
    if os.name == "nt":
        major, minor = sys.version_info[:2]
        for name in ("python.exe", f"python{major}{minor}.dll", f"python{major}.dll"):
            p = base / name
            if p != run and _readable(p):
                parts.append(p)
    if sys.prefix != sys.base_prefix and _readable(Path(sys.prefix) / "pyvenv.cfg"):
        parts.append(Path(sys.prefix) / "pyvenv.cfg")
    return run, tuple(parts)


def executable_path(spec: CheckSpec) -> Path:
    if spec.uses_python:
        run, _ = interpreter()
        return run if run is not None else Path(sys.executable or "python")
    return Path(spec.argv[0])


def executable_digest(spec: CheckSpec) -> tuple[str | None, str | None]:
    """(sha256 of the executable's content, error). For ``{python}``: every file of the interpreter."""

    if spec.uses_python:
        run, parts = interpreter()
        if run is None:
            return None, "실행할 수 있는 Python 실행 파일을 확인할 수 없음"
        try:
            return _sha(json.dumps([[str(p), _file_sha(p)] for p in parts]).encode("utf-8")), None
        except OSError as exc:
            return None, f"Python 실행 파일을 읽을 수 없음 ({type(exc).__name__})"
    path = executable_path(spec)
    try:
        if not path.is_file():
            return None, f"실행 파일이 없음 ({path.name})"
        return _file_sha(path), None
    except OSError as exc:
        return None, f"실행 파일을 읽을 수 없음 ({path.name}: {type(exc).__name__})"


def _env_key(name: str) -> str:
    return name.upper() if os.name == "nt" else name


def child_environment(spec: CheckSpec, repo: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """Only what the check needs: start-up essentials, the allowed names, fixed values and repository paths."""

    lookup = {_env_key(k): (k, v) for k, v in environ.items()}
    env: dict[str, str] = {}
    # BASE_ENV_NAMES is fixed here; env_allow names were refused at parse time if denied
    for name in (*BASE_ENV_NAMES, *spec.env_allow):
        hit = lookup.get(_env_key(name))
        if hit is not None:
            env[hit[0]] = hit[1]
    for name, value in spec.env_set:
        env[name] = value
    for name, paths in spec.env_paths:
        env[name] = os.pathsep.join(str(repo) if p == "." else str(repo / p) for p in paths)
    return env


def redact(text: str, environ: Mapping[str, str]) -> str:
    """Replaces values of credential-like variables of this process with ``***``."""

    for name, value in environ.items():
        if value and len(value) >= 4 and denied_env_name(name):
            text = text.replace(value, "***")
    return text


@dataclass(frozen=True)
class Identity:
    digest: str | None
    error: str | None = None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _tree_hash(target: Path, root: Path) -> str:
    """Content of a file, or of every file below a folder (all of them: ignored, hidden or not)."""

    if target.is_file():
        return _file_sha(target)
    entries = []
    for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = p.relative_to(target).as_posix()
            if p.is_symlink():
                entries.append((rel, "link", os.readlink(p)))
            else:
                entries.append((rel, _file_sha(p)))
    return _digest16(entries)


def environment_identity(spec: CheckSpec, repo: Path, environ: Mapping[str, str],
                         exe_digest: str | None = None, exe_error: str | None = None) -> Identity:
    repo = Path(repo).resolve()
    if exe_digest is None and exe_error is None:
        exe_digest, exe_error = executable_digest(spec)
    if exe_digest is None:
        return Identity(None, exe_error)
    exe = executable_path(spec)
    try:
        real = str(Path(os.path.realpath(exe)))
    except OSError:
        return Identity(None, "실행 파일 경로를 확인할 수 없음")
    env = child_environment(spec, repo, environ)
    cwd = repo if spec.cwd == "." else repo / spec.cwd
    parts: dict[str, Any] = {
        "executable": [real, exe_digest],
        "platform": [sys.platform, platform.machine()],
        "env": sorted([_env_key(k), _sha(v.encode("utf-8", "surrogatepass"))] for k, v in env.items()),
    }
    if spec.uses_python:
        parts["python"] = [sys.version, sys.base_prefix, sys.implementation.cache_tag]
    args = []
    try:
        for arg in spec.argv[1:]:
            if not arg or arg.startswith("-"):
                continue
            candidate = Path(arg) if _is_absolute(arg) else cwd / arg
            if candidate.is_file():
                resolved = candidate.resolve()
                if spec.scope == "scoped" and not _inside(resolved, repo):
                    return Identity(None, f"인자 {arg}이(가) 저장소 밖 파일을 가리킴")
                args.append([arg, _file_sha(resolved)])
        parts["argv_files"] = args
        env_inputs = []
        for rel in spec.environment_inputs:
            target = repo / rel
            if not target.exists():
                return Identity(None, f"실행 환경 입력이 없음 ({rel})")
            if not _inside(target.resolve(), repo):
                return Identity(None, f"실행 환경 입력이 저장소 밖을 가리킴 ({rel})")
            env_inputs.append([rel, _tree_hash(target.resolve(), repo)])
        parts["environment_inputs"] = env_inputs
    except OSError as exc:
        return Identity(None, f"실행 환경을 읽을 수 없음 ({type(exc).__name__})")
    return Identity(_digest16(parts))


def effective_digest(task: Task, check: Check, spec: CheckSpec, identity: str) -> str:
    return _digest16(["check-allowlist@1", check_digest(task, check), spec.definition_digest, identity])


# --- the files a check reads ------------------------------------------------------------


def _relative_set(paths: Iterable[Path], repo: Path) -> frozenset[str]:
    out = set()
    for p in paths:
        try:
            out.add(Path(p).resolve().relative_to(repo).as_posix())
        except (ValueError, OSError):
            continue
    return frozenset(out)


def _skipped(rel: str, excluded: frozenset[str]) -> bool:
    parts = rel.split("/")
    return (rel in excluded or any(p in CACHE_DIRS or p == ".git" for p in parts[:-1])
            or parts[-1].endswith(CACHE_SUFFIXES) or is_tool_file_name(parts[-1]))


def _is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


class _Links:
    """Caches whether a folder between the repository root and a file is a link or junction."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.seen: dict[str, bool] = {}

    def through_link(self, rel: str) -> bool:
        parts = rel.split("/")
        for i in range(1, len(parts) + 1):
            key = "/".join(parts[:i])
            if key not in self.seen:
                self.seen[key] = _is_link(self.repo / key)
            if self.seen[key]:
                return True
        return False


def _listed(git: GitReader, pathspecs: tuple[str, ...] = ()) -> list[str]:
    args = ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    if pathspecs:
        args += ["--", *(f":(literal){p}" for p in pathspecs)]
    return sorted({p for p in git.run(*args).split("\0") if p})


def _hash_files(repo: Path, rels: Iterable[str], strict: bool) -> tuple[list, str | None]:
    links = _Links(repo)
    entries = []
    for rel in rels:
        path = repo / rel
        if links.through_link(rel):
            if strict:
                return [], f"선언한 입력 안에 심볼릭 링크·연결 지점이 있음 ({rel})"
            try:
                resolved = path.resolve()
            except OSError:
                return [], f"링크를 확인할 수 없음 ({rel})"
            if not _inside(resolved, repo):
                return [], f"저장소 밖을 가리키는 링크가 있음 ({rel})"
            entries.append((rel, "link", _file_sha(resolved) if resolved.is_file() else "-"))
            continue
        if path.is_dir():
            return [], f"하위 모듈 등 폴더 항목은 지원하지 않음 ({rel})"
        if not path.exists():
            entries.append((rel, "-"))  # tracked, deleted on disk
            continue
        entries.append((rel, _file_sha(path)))
    return entries, None


def global_source_state(repo: Path, exclude: Iterable[Path] = (), git: GitReader | None = None) -> SourceState:
    """Every file Git lists as tracked or untracked-not-ignored, read from disk."""

    repo = Path(repo).resolve()
    git = git or GitReader(repo)
    excluded = _relative_set(exclude, repo)
    try:
        prefix = git.run("rev-parse", "--show-prefix").strip()
        if prefix:
            return SourceState(None, 0, "--repo가 Git 저장소의 최상위 폴더가 아님")
        rels = [r for r in _listed(git) if not _skipped(r, excluded)]
        entries, error = _hash_files(repo, rels, strict=False)
    except GitError as exc:
        return SourceState(None, 0, f"Git으로 검증 대상 파일 목록을 확인할 수 없음 ({exc.message})")
    except OSError as exc:
        return SourceState(None, 0, f"검증 대상 파일을 읽을 수 없음 ({type(exc).__name__})")
    if error:
        return SourceState(None, 0, error)
    return SourceState(_digest16(["global", entries]), len(entries))


def scoped_source_state(repo: Path, spec: CheckSpec, exclude: Iterable[Path] = (),
                        git: GitReader | None = None) -> SourceState:
    """The files Git lists under the declared inputs. Anything that cannot be fingerprinted makes it unknown."""

    repo = Path(repo).resolve()
    git = git or GitReader(repo)
    excluded = _relative_set(exclude, repo)
    try:
        prefix = git.run("rev-parse", "--show-prefix").strip()
        if prefix:
            return SourceState(None, 0, "--repo가 Git 저장소의 최상위 폴더가 아님")
        for rel in spec.declared_inputs:
            target = repo / rel
            if not target.exists():
                return SourceState(None, 0, f"선언한 입력 경로가 없음 ({rel})")
            try:
                actual = target.resolve().relative_to(repo).as_posix()
            except ValueError:
                return SourceState(None, 0, f"선언한 입력 경로가 저장소 밖을 가리킴 ({rel})")
            if actual != rel:
                return SourceState(None, 0, f"선언한 입력 경로가 실제 경로와 다름 ({rel} → {actual})")
        rels = [r for r in _listed(git, spec.declared_inputs) if not _skipped(r, excluded)]
        for rel in spec.declared_inputs:
            if not any(r == rel or r.startswith(rel + "/") for r in rels):
                return SourceState(None, 0, f"선언한 입력에 Git이 보는 파일이 없음 (무시·비어 있음: {rel})")
        entries, error = _hash_files(repo, rels, strict=True)
    except GitError as exc:
        return SourceState(None, 0, f"Git으로 선언한 입력을 확인할 수 없음 ({exc.message})")
    except OSError as exc:
        return SourceState(None, 0, f"선언한 입력을 읽을 수 없음 ({type(exc).__name__})")
    if error:
        return SourceState(None, 0, error)
    return SourceState(_digest16(["scoped", list(spec.declared_inputs), entries]), len(entries))


# --- approval ---------------------------------------------------------------------------


class ApprovalStatus(str, Enum):
    APPROVED = "approved"
    NOT_APPROVED = "not_approved"
    DEFINITION_CHANGED = "definition_changed"
    EXECUTABLE_CHANGED = "executable_changed"
    EXECUTABLE_UNKNOWN = "executable_unknown"
    RECORD_UNREADABLE = "record_unreadable"


APPROVAL_TEXT = {
    ApprovalStatus.APPROVED: "사용자 승인됨",
    ApprovalStatus.NOT_APPROVED: "사용자 승인 없음",
    ApprovalStatus.DEFINITION_CHANGED: "승인 후 정의가 바뀜 · 재승인 필요",
    ApprovalStatus.EXECUTABLE_CHANGED: "승인 후 실행 파일 내용이 바뀜 · 재승인 필요",
    ApprovalStatus.EXECUTABLE_UNKNOWN: "실행 파일을 확인할 수 없음",
    ApprovalStatus.RECORD_UNREADABLE: "승인 기록을 읽을 수 없음",
}


@dataclass(frozen=True)
class CheckApproval:
    check_id: str
    definition: str
    executable: str
    approved_at: str
    note: str | None = None


def _approval_entries(path: Path) -> tuple[dict[str, CheckApproval], str | None]:
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, f"{path.name}: 읽을 수 없음"
    try:
        data = _obj(data, "$", ("schema", "approvals"), ())
        if data["schema"] != APPROVAL_SCHEMA:
            raise CheckConfigError(f"$.schema: '{APPROVAL_SCHEMA}'가 아님")
        if not isinstance(data["approvals"], list):
            raise CheckConfigError("approvals: 목록이 아님")
        out = {}
        for i, raw in enumerate(data["approvals"]):
            where = f"approvals[{i}]"
            raw = _obj(raw, where, ("check", "definition", "executable", "approved_at", "method"), ("note",))
            if raw["method"] != "interactive-confirmation":
                raise CheckConfigError(f"{where}.method: 알 수 없는 승인 방법")
            for key in ("definition", "executable"):
                if not isinstance(raw[key], str) or not re.fullmatch(r"[0-9a-f]{64}", raw[key]):
                    raise CheckConfigError(f"{where}.{key}: sha256 16진수 64자가 아님")
            entry = CheckApproval(_text(raw["check"], f"{where}.check"), raw["definition"], raw["executable"],
                                  _text(raw["approved_at"], f"{where}.approved_at"),
                                  raw.get("note") if isinstance(raw.get("note"), str) else None)
            out[entry.check_id] = entry
        return out, None
    except CheckConfigError as exc:
        return {}, f"{path.name}: {exc.message}"


def approval_status(registry: CheckRegistry, spec: CheckSpec, exe_digest: str | None) -> ApprovalStatus:
    entries, error = _approval_entries(registry.approval_path)
    if error:
        return ApprovalStatus.RECORD_UNREADABLE
    entry = entries.get(spec.check_id)
    if entry is None:
        return ApprovalStatus.NOT_APPROVED
    if entry.definition != spec.definition_digest:
        return ApprovalStatus.DEFINITION_CHANGED
    if exe_digest is None:
        return ApprovalStatus.EXECUTABLE_UNKNOWN
    if entry.executable != exe_digest:
        return ApprovalStatus.EXECUTABLE_CHANGED
    return ApprovalStatus.APPROVED


def confirmation_code(spec: CheckSpec, exe_digest: str) -> str:
    """What the person types to approve: the check ID and 8 hex of the definition and executable."""

    return f"{spec.check_id} {_sha((spec.definition_digest + exe_digest).encode())[:8]}"


def record_approval(registry: CheckRegistry, check_ids: Iterable[str], confirm: Callable[[CheckSpec, str, str], bool],
                    *, note: str | None = None, lock_timeout: float = 30.0,
                    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> tuple[str, ...]:
    """Approves each check whose confirmation the person gave; returns the approved IDs.

    ``confirm(spec, executable_path, code)`` must return True only when the
    person typed ``code``. Nothing is written when no check was confirmed or
    the existing record cannot be read.
    """

    path = registry.approval_path
    approved = []
    with exclusive(path.with_name(path.name + ".lock"), lock_timeout):
        entries, error = _approval_entries(path)
        if error:
            raise CheckConfigError(f"기존 승인 기록을 읽을 수 없어 덮어쓰지 않음 ({error})")
        for cid in check_ids:
            spec = registry.get(cid)
            if spec is None:
                raise CheckConfigError(f"검증 명령 목록에 없는 ID '{cid}'")
            exe_digest, exe_error = executable_digest(spec)
            if exe_digest is None:
                raise CheckConfigError(f"{cid}: {exe_error} · 승인하지 않음")
            if not confirm(spec, str(executable_path(spec)), confirmation_code(spec, exe_digest)):
                continue
            entries[cid] = CheckApproval(cid, spec.definition_digest, exe_digest,
                                         now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), note)
            approved.append(cid)
        if approved:
            from .verification import write_json  # verification imports this module

            write_json(path, {"schema": APPROVAL_SCHEMA, "approvals": [
                {"check": a.check_id, "definition": a.definition, "executable": a.executable,
                 "approved_at": a.approved_at, "method": "interactive-confirmation",
                 **({"note": a.note} if a.note else {})}
                for a in sorted(entries.values(), key=lambda a: a.check_id)]})
    return tuple(approved)


# --- the current state of every allowlist check -------------------------------------------


@dataclass(frozen=True)
class CheckCurrent:
    spec: CheckSpec
    approval: ApprovalStatus
    identity: Identity
    source: SourceState
    executable_digest: str | None = None

    @property
    def approved(self) -> bool:
        return self.approval is ApprovalStatus.APPROVED


@dataclass(frozen=True)
class CheckContext:
    """Allowlist checks judged against the repository as it is now (built once per read)."""

    registry: CheckRegistry
    current: Mapping[str, CheckCurrent] = field(default_factory=dict)

    def covers(self, check_id: str) -> bool:
        return check_id in self.current

    def spec(self, check_id: str) -> CheckSpec | None:
        c = self.current.get(check_id)
        return c.spec if c else None

    def approved(self, check_id: str) -> bool:
        c = self.current.get(check_id)
        return c is not None and c.approved

    def check_digest(self, task: Task, check: Check) -> str | None:
        c = self.current.get(check.check_id)
        if c is None or c.identity.digest is None:
            return None
        return effective_digest(task, check, c.spec, c.identity.digest)

    def source(self, check_id: str) -> SourceState | None:
        c = self.current.get(check_id)
        if c is None:
            return None
        if c.identity.digest is None:  # the environment is part of what was verified
            return SourceState(None, 0, c.identity.error)
        return c.source


def check_current(registry: CheckRegistry, spec: CheckSpec, repo: Path, exclude: Iterable[Path],
                  environ: Mapping[str, str], git: GitReader | None = None,
                  global_state: Callable[[], SourceState] | None = None) -> CheckCurrent:
    repo = Path(repo).resolve()
    exe_digest, exe_error = executable_digest(spec)
    approval = approval_status(registry, spec, exe_digest)
    identity = environment_identity(spec, repo, environ, exe_digest, exe_error)
    exclude = (*exclude, *registry.own_files())
    if spec.scope == "scoped":
        source = scoped_source_state(repo, spec, exclude, git)
    else:
        source = global_state() if global_state is not None else global_source_state(repo, exclude, git)
    return CheckCurrent(spec, approval, identity, source, exe_digest)


def read_context(registry: CheckRegistry, repo: str | Path, exclude: Iterable[Path] = (),
                 git: GitReader | None = None, environ: Mapping[str, str] | None = None,
                 only: Iterable[str] | None = None) -> CheckContext:
    """``only`` limits the work to the check IDs a plan uses."""

    repo = Path(repo).resolve()
    environ = os.environ if environ is None else environ
    exclude = tuple(exclude)
    wanted = set(only) if only is not None else set(registry.checks)
    cache: list[SourceState] = []

    def shared_global() -> SourceState:
        if not cache:
            cache.append(global_source_state(repo, (*exclude, *registry.own_files()), git))
        return cache[0]

    current = {cid: check_current(registry, spec, repo, exclude, environ, git, shared_global)
               for cid, spec in registry.checks.items() if cid in wanted}
    return CheckContext(registry, current)


def plan_check_ids(plan: TaskPlan) -> set[str]:
    return {c.check_id for t in plan.tasks for c in t.checks}


# --- judging what a check printed ---------------------------------------------------------


@dataclass(frozen=True)
class Judgement:
    outcome: Outcome | None  # None: nothing is recorded (see refusal)
    summary: str
    refusal: str | None = None


_RAN = re.compile(r"^Ran (\d+) tests? in ")


def _short(text: str, environ: Mapping[str, str]) -> str:
    text = redact(" ".join(text.split()), environ)
    return text if len(text) <= SUMMARY_LIMIT else text[:SUMMARY_LIMIT - 3] + "..."


def judge(spec: CheckSpec, exit_code: int, stdout: str, stderr: str, truncated: bool,
          environ: Mapping[str, str]) -> Judgement:
    """What the exit code means for this kind of check; a pass needs proof that tests ran."""

    cut = " · 출력 일부 생략" if truncated else ""
    if spec.parser == "exit_code":
        outcome = Outcome.PASSED if exit_code == 0 else Outcome.FAILED
        return Judgement(outcome, f"{spec.kind} 종료 코드 {exit_code}{cut}")
    lines = [line.strip() for line in (stderr + "\n" + stdout).splitlines() if line.strip()]
    if spec.parser == "unittest":
        ran = next((line for line in lines if _RAN.match(line)), None)
        count = int(_RAN.match(ran).group(1)) if ran else None
        final = next((line for line in reversed(lines) if line.startswith(("OK", "FAILED", "NO TESTS RAN"))), None)
        summary = " · ".join(p for p in (ran.split(" in ")[0] if ran else None, final) if p) or "테스트 요약 없음"
        no_tests = bool(final and final.startswith("NO TESTS RAN")) or count == 0
    else:
        pattern = re.compile(spec.count_pattern)
        hits = [(line, m) for line in lines for m in [pattern.search(line)] if m]
        count = int(hits[-1][1].group(1)) if hits and hits[-1][1].group(1) and hits[-1][1].group(1).isdigit() else None
        summary = hits[-1][0] if hits else "테스트 수 출력 없음"
        no_tests = count == 0
    summary = _short(summary, environ) + cut
    if exit_code != 0:
        return Judgement(Outcome.FAILED, summary)
    if truncated:
        return Judgement(None, summary, "출력이 상한을 넘어 일부가 생략돼 테스트 수를 확인할 수 없음 · 통과로 기록하지 않음")
    if no_tests:
        return Judgement(None, summary, "실행된 테스트가 없음 · 통과로 기록하지 않음")
    if count is None:
        return Judgement(None, summary, "실행된 테스트 수를 확인할 수 없어 통과로 기록하지 않음")
    return Judgement(Outcome.PASSED, summary)


# --- final approval needs a current global pass --------------------------------------------


def global_gate(plan: TaskPlan, progress, context: CheckContext) -> list[tuple[str, str]]:
    """(subject, text) for each reason a scoped pass cannot lead to final approval yet."""

    from .progress import CheckState  # progress imports codebase only; keep the import local

    used = plan_check_ids(plan)
    scoped = sorted(cid for cid in used if (s := context.spec(cid)) is not None and s.scope == "scoped")
    required = context.registry.required_global
    if not scoped and not required:
        return []
    out = []
    if scoped and not required:
        out.append(("", f"Scoped 검증 {', '.join(scoped)} 사용 · 검증 명령 목록에 필수 Global 검증(required_global)이 없음"))
    states = {(tp.task.task_id, cp.check.check_id): cp.state for tp in progress.tasks for cp in tp.checks}
    for rid in required:
        hits = [state for (_, cid), state in states.items() if cid == rid]
        if not hits:
            out.append((rid, f"필수 Global 검증 {rid}이(가) 작업 정의에 없음 · Local 통과만으로 승인할 수 없음"))
        elif any(state is not CheckState.PASSED for state in hits):
            out.append((rid, f"필수 Global 검증 {rid}의 현재 통과 결과 없음 · Local 통과만으로 승인할 수 없음"))
    return out


# --- command line ---------------------------------------------------------------------------

CHECKS_HELP = ("사용자가 승인한 추가 검증 명령 목록(check-allowlist@1). 승인 기록과 정의·실행 파일이 맞는 항목만 실행합니다. "
               "지정하지 않으면 내장 unit-tests만 쓰며 이전과 같습니다.")


def add_checks_argument(parser) -> None:
    parser.add_argument("--checks", metavar="ALLOWLIST_JSON", help=CHECKS_HELP)


def describe(spec: CheckSpec) -> str:
    """The exact argv, folder, role and scope a person confirms before a run (local screens only)."""

    scope = spec.scope if spec.scope == "global" else f"scoped ({', '.join(spec.declared_inputs)})"
    return (f"{spec.argv_text(str(executable_path(spec)))} · 폴더 {spec.cwd} · 역할 {spec.role} · "
            f"종류 {spec.kind} · 범위 {scope}")
