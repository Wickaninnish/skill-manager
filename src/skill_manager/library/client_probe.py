"""Opt-in discovery checks using disposable manifests, never a model request."""

from __future__ import annotations

import base64
import errno
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode

from .diagnostics import read_unit
from .packages import LibraryError, component, inspect, linked
from .paths import children, clean_path, io_path
from .platforms import CLAUDE, OPEN, QODER, entry_names, location

COMMANDS = {CLAUDE: "claude", OPEN: "opencode", QODER: "qodercli"}
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LIMIT = 8 * 1024 * 1024


@dataclass
class Entry:
    path: Path
    name: str
    digest: str
    personal: bool
    relative: Path
    alias: str = ""
    conflict: bool = False
    declared: bool = True
    invocable: bool = True

    @property
    def seen(self):
        return bool(self.alias)


@dataclass
class Result:
    client: str
    version: str
    items: list[Entry]

    def render(self):
        seen = sum(e.seen for e in self.items)
        risk = sum(e.conflict for e in self.items)
        lines = [
            f"{self.client} {self.version}   ·   隔离识别 {seen}/{len(self.items)} 份   ·   同名待核对 {risk} 份",
            "只检查目录和名称。原客户端的启停、登录配置、脚本和任务调用均未验证。",
        ]
        if risk:
            lines.append("一次选择不能证明固定优先级。请保留一个所需版本或使用不同的技能名。")
        for entry in self.items:
            text = "清单未列出" if not entry.seen else f"清单入口  {entry.alias}"
            if entry.conflict:
                text = "同名待核对  ·  " + text
            scope = "个人" if entry.personal else "项目"
            lines.extend(("", f"{entry.name}  ·  {scope}  ·  {text}", str(entry.path)))
        return "\n".join(lines)


def candidates(lib, project, client, name=""):
    """Limit reads to ordinary packages in active registered native roots."""
    entries = []
    by_name = defaultdict(list)
    match = name.strip().casefold()
    for root in lib.roots.values():
        base = Path(root["path"])
        scope = location(base, lib.home)
        if (
            not root["active"]
            or not scope
            or client not in scope.clients
            or (scope.project and scope.project != project)
        ):
            continue
        if linked(base) or not io_path(base).is_dir() or io_path(base).resolve() != io_path(base):
            raise LibraryError(f"目录离线或包含重定向，无法核对。\n{base}")
        for folder in sorted(children(base)):
            if folder.name.startswith(".") or linked(folder) or not io_path(folder).is_dir():
                continue
            if not (io_path(folder) / "SKILL.md").is_file():
                continue
            pkg = inspect(folder)
            leaf = component(folder.name)
            unit = read_unit(folder, folder, "", pkg, "未核实")
            if unit.problem:
                raise LibraryError(unit.problem)
            row = Entry(
                folder,
                pkg.name,
                pkg.digest,
                not scope.project,
                scope.relative / leaf,
                declared="name" in unit.header,
                invocable=unit.header.get("user-invocable") is not False,
            )
            entries.append(row)
            for key in entry_names(client, pkg.name, leaf):
                by_name[key].append(row)
    for group in by_name.values():
        if len({e.digest for e in group}) > 1:
            for entry in group:
                entry.conflict = True
    if match:
        # Filtering one declaration must not make an otherwise shadowed command win.
        selected = set()
        pending = {match}
        while pending:
            for row in by_name.pop(pending.pop(), ()):
                if row.path not in selected:
                    selected.add(row.path)
                    pending.update(entry_names(client, row.name, row.path.name))
        entries = [e for e in entries if e.path in selected]
    if not entries:
        raise LibraryError(
            f"{client} 的已登记个人目录和所选项目中未找到匹配的普通技能。"
            "请核对项目、声明名、目录和扫描设置。未向客户端发送命令。"
        )
    if len(entries) > 2000:
        raise LibraryError("待核对位置超过 2000 个，请填写具体的技能名。")
    return entries


def environment(home, project, generation):
    """Do not inherit user tokens, plugin configuration or another major version's DB."""
    allowed = {
        "WINDIR",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PATHEXT",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "LANG",
        "COMMONPROGRAMFILES",
        "COMMONPROGRAMW6432",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    paths = {
        "HOME": home,
        "USERPROFILE": home,
        "APPDATA": home / "roaming",
        "LOCALAPPDATA": home / "local",
        "XDG_CONFIG_HOME": home / ".config",
        "XDG_CACHE_HOME": home / generation / "cache",
        "XDG_DATA_HOME": home / generation / "data",
        "XDG_STATE_HOME": home / generation / "state",
        "CLAUDE_CONFIG_DIR": home / ".claude",
        "TEMP": home / "tmp",
        "TMP": home / "tmp",
        "TMPDIR": home / "tmp",
    }
    for key, path in paths.items():
        io_path(path).mkdir(exist_ok=True, parents=True)
        env[key] = str(path)
    env.update(
        PATH=os.pathsep.join(
            part
            for part in os.get_exec_path()
            if Path(part).is_absolute() and Path(part) not in (Path.cwd(), project)
        ),
        HOMEDRIVE=home.drive,
        HOMEPATH=str(home)[len(home.drive) :],
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_CEILING_DIRECTORIES=str(project.parent),
        NO_COLOR="1",
        ANTHROPIC_BASE_URL="http://127.0.0.1:1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_TELEMETRY="1",
        DISABLE_AUTOUPDATER="1",
        DISABLE_ERROR_REPORTING="1",
        OPENCODE_DISABLE_AUTOUPDATE="1",
        OPENCODE_DISABLE_MODELS_FETCH="1",
        OPENCODE_DISABLE_DEFAULT_PLUGINS="1",
    )
    return env


def _native(path: Path) -> bool:
    """Filter out executable script shims. A matching header does not establish trust."""
    try:
        if not path.is_file() or not os.access(path, os.X_OK):
            return False
        with path.open("rb") as stream:
            header = stream.read(4)
    except OSError:
        return False
    if os.name == "nt":
        return header.startswith(b"MZ")
    if sys.platform == "darwin":
        # Mach-O and universal images, in either byte order.
        magic = {0xFEEDFACE, 0xFEEDFACF, 0xCAFEBABE, 0xCAFEBABF}
        return any(int.from_bytes(header, order) in magic for order in ("big", "little"))
    return header == b"\x7fELF"


def executable(path: Path, client: str) -> Path:
    expected = COMMANDS[client] + (".exe" if os.name == "nt" else "")
    if not path.is_absolute() or path.name.casefold() != expected or not _native(path):
        raise LibraryError(f"请先选择可信的 {expected} 原生程序，脚本包装器不能用于核对。")
    return path


def find_client(client, project=None):
    """Suggest an installed native binary only. Execution always needs a click."""
    name = COMMANDS[client] + (".exe" if os.name == "nt" else "")
    paths = [Path(part.strip('"')) / name for part in os.get_exec_path() if part]
    if os.name == "nt" and os.environ.get("APPDATA"):
        modules = Path(os.environ["APPDATA"]) / "npm/node_modules"
        for package in {
            CLAUDE: ("@anthropic-ai/claude-code/bin",),
            OPEN: ("@opencode/cli-windows-x64/bin", "opencode-windows-x64/bin"),
            QODER: (),
        }[client]:
            paths.append(modules / package / name)
    for candidate in paths:
        try:
            if not candidate.is_absolute() or candidate.parent == Path.cwd():
                continue
            binary = candidate.resolve()
            if project and binary.is_relative_to(project.resolve()):
                continue
            if _native(binary):
                return candidate
        except (OSError, RuntimeError):
            continue
    return None


def _run(exe, args, cwd, env, stdin=b""):
    p = subprocess.run(
        [str(exe), *args],
        input=stdin,
        cwd=cwd,
        env=env,
        capture_output=True,
        timeout=35,
        creationflags=HIDDEN,
    )
    if p.returncode:
        raise LibraryError(f"客户端退出码 {p.returncode}，未能核实清单。请核对原生程序与版本。")
    if len(p.stdout) > LIMIT:
        raise LibraryError("客户端清单超出读取上限，请按名称分批核对。")
    return p.stdout.decode("utf8")


def ready_list(read, project, marker, expected, *, pause=time.sleep):
    """A listening socket, a 503 or a 200 with an empty list is not readiness."""
    previous = None
    stable = 0
    for _ in range(45):
        status, payload = read()
        if status == 200:
            if clean_path(payload["location"]["directory"]) != project:
                raise LibraryError("OpenCode 返回的项目与核对目录不一致。")
            rows = payload["data"]
            if not isinstance(rows, list):
                raise LibraryError("OpenCode 清单格式无法识别。")
            names = {item["name"] for item in rows}
            if marker in names:
                stable = stable + 1 if rows == previous else 1
                if stable >= 2 and (expected <= names or stable >= 10):
                    return rows
            else:
                stable = 0
            previous = rows
        elif status != 503:
            raise LibraryError(f"OpenCode 本机服务返回 HTTP {status}，无法核实清单。")
        else:
            stable = 0
        pause(0.35)
    raise LibraryError("OpenCode 清单尚未就绪，无法核实。请稍后重试。")


def _opencode2(exe, cwd, env, marker, expected):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(24)
    auth = base64.b64encode(("opencode:" + token).encode()).decode()
    query = urlencode({"location[directory]": str(cwd)})
    deadline = time.monotonic() + 27
    server = subprocess.Popen(
        [str(exe), "serve", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=cwd,
        env={**env, "OPENCODE_SERVER_PASSWORD": token},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=HIDDEN,
    )

    def read():
        if server.poll() is not None or time.monotonic() >= deadline:
            raise LibraryError("OpenCode 本机服务提前退出或超时，请检查版本。")
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            conn.request("GET", "/api/skill?" + query, headers={"Authorization": "Basic " + auth})
            reply = conn.getresponse()
            if reply.status != 200:
                return reply.status, None
            data = reply.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise LibraryError("OpenCode 清单过大，请按名称分批核对。")
            return 200, json.loads(data)
        except (ConnectionError, TimeoutError):
            return 503, None
        finally:
            conn.close()

    try:
        return ready_list(read, cwd, marker, expected)
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=4)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=4)


def _discover(client, version, exe, cwd, env, marker, expected):
    if client == CLAUDE:
        request = {
            "type": "control_request",
            "request_id": marker,
            "request": {"subtype": "initialize", "hooks": {}},
        }
        response = _run(
            exe,
            [
                "--print",
                "--verbose",
                "--output-format",
                "stream-json",
                "--input-format",
                "stream-json",
                "--no-session-persistence",
                "--strict-mcp-config",
            ],
            cwd,
            env,
            (json.dumps(request) + "\n").encode(),
        )
        for line in response.splitlines():
            obj = json.loads(line)
            if obj.get("type") != "control_response":
                continue
            reply = obj["response"]
            if reply.get("request_id") == marker and reply.get("subtype") == "success":
                return [
                    (
                        r["name"],
                        r["description"].removesuffix(r.get("descriptionEnding") or ""),
                        None,
                    )
                    for r in reply["response"]["commands"]
                ]
        raise LibraryError("Claude Code 未确认初始化，无法核实命令清单。")
    if client == QODER:
        result = _run(exe, ["skills", "list"], cwd, env)
        rows = re.findall(
            r"(?m)^([^\r\n]+?) \[(?:on|off)\](?:[ \t]+\[[^\]\r\n]+\])*"
            r"\s+Description:\s+([^\r\n]+)\s+Location:\s+([^\r\n]+)",
            result,
        )
        if not rows and "Discovered Agent Skills:" not in result:
            raise LibraryError("Qoder 清单格式无法识别，请使用原生客户端并核对版本。")
        return [(name, desc.strip(), clean_path(path.strip())) for name, desc, path in rows]
    if version.startswith("1."):
        rows = json.loads(_run(exe, ["debug", "skill"], cwd, env))
        key = "location"
    elif version.startswith("2."):
        rows = _opencode2(exe, cwd, env, marker, expected)
        key = "path"
    else:
        raise LibraryError("仅支持 OpenCode 1 和 2 的本地清单接口。")
    return [(r["name"], r["description"], clean_path(r[key])) for r in rows]


def _manifest(folder, name, tag, invocable=True):
    out = io_path(folder)
    out.mkdir(parents=True)
    fields = [f"description: {tag}"]
    if name:
        fields.append("name: " + json.dumps(name, ensure_ascii=False))
    if not invocable:
        fields.append("user-invocable: false")
    (out / "SKILL.md").write_text("\n".join(["---", *fields, "---", "Probe.", ""]), encoding="utf8")


def _bound_project(cwd):
    # An empty .git directory is not a discovery boundary for OpenCode 1.
    git = io_path(cwd) / ".git"
    (git / "objects").mkdir(parents=True)
    (git / "refs/heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    (git / "config").write_text(
        "[core]\nrepositoryformatversion = 0\nbare = false\n", encoding="ascii"
    )


def _opencode_roots(home, cwd, env, *, legacy=False):
    # Version 2 can look above a Git root. Version 1 does so when git is
    # absent, even if the temporary worktree contains a valid .git directory.
    roots = [cwd / ".agents/skills", cwd / ".claude/skills", home / ".config/opencode/skills"]
    if legacy:
        # Turning off project configuration alone does not stop discovery
        # of .agents and .claude in ancestors. Supply all seven roots directly.
        env["OPENCODE_DISABLE_EXTERNAL_SKILLS"] = "1"
        roots.extend(
            (
                home / ".agents/skills",
                home / ".claude/skills",
                home / ".opencode/skills",
                cwd / ".opencode/skills",
            )
        )
    env.update(
        OPENCODE_DISABLE_PROJECT_CONFIG="1",
        OPENCODE_CONFIG_DIR=str(cwd / ".opencode"),
        OPENCODE_CONFIG_CONTENT=json.dumps({"skills": {"paths": list(map(str, roots))}}),
    )


def _cleanup_workspace(workspace):
    # A Windows child may still be releasing its working directory after exit.
    for delay in (0, 0.1, 0.25, 0.5, 1.0):
        if delay:
            time.sleep(delay)
        try:
            workspace.cleanup()
            return ""
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EPERM, errno.EBUSY, errno.ENOTEMPTY):
                break
    return f"无法清理核对用临时目录。请待客户端退出后检查该目录。\n{clean_path(workspace.name)}"


@contextmanager
def _workspace():
    workspace = tempfile.TemporaryDirectory(
        prefix="sm-", dir=io_path(Path(tempfile.gettempdir()).resolve())
    )
    try:
        yield clean_path(workspace.name)
    except BaseException as exc:
        if warning := _cleanup_workspace(workspace):
            if isinstance(exc, (LibraryError, OSError)):
                raise LibraryError(f"{exc}\n{warning}") from exc
            exc.add_note(warning)
        raise
    else:
        if warning := _cleanup_workspace(workspace):
            raise LibraryError(warning)


def check(lib, project, client, exe, name="") -> Result:
    """Start one explicitly selected native client on synthetic, non-executable data."""
    entries = candidates(lib, project, client, name)
    exe = executable(exe, client)
    marker = "sm-ready-" + secrets.token_hex(8)
    with _workspace() as base:
        try:
            home, cwd = base / "h", base / "p"
            _bound_project(cwd)
            env = environment(home, cwd, "version")
            if client == OPEN:
                env["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
                env["OPENCODE_DISABLE_EXTERNAL_SKILLS"] = "1"
            version = re.search(r"\b[vV]?(\d+\.\d+\.\d+)", _run(exe, ["--version"], cwd, env))
            if not version:
                raise LibraryError("未能读取客户端版本，未继续启动核对。")
            version = version[1]
            env = environment(home, cwd, COMMANDS[client] + version.split(".")[0])
            sent = {}
            for index, row in enumerate(entries):
                folder = (home if row.personal else cwd) / row.relative
                tag = f"{marker}-{index}"
                _manifest(folder, row.name if row.declared else None, tag, row.invocable)
                sent[tag] = (row, folder / "SKILL.md")
            if client == OPEN:
                _opencode_roots(home, cwd, env, legacy=version.startswith("1."))
                if version.startswith("2."):
                    _manifest(cwd / ".opencode/skills" / marker, marker, marker)
            rows = _discover(client, version, exe, cwd, env, marker, {e.name for e in entries})
            for alias, tag, path in rows:
                if tag in sent:
                    row, doc = sent[tag]
                    if path is not None and path != doc:
                        raise LibraryError("客户端报告的位置与临时副本不一致，无法确认来源。")
                    row.alias = component(alias)
            return Result(client, version, entries)
        except LibraryError:
            raise
        except subprocess.TimeoutExpired as exc:
            raise LibraryError("客户端清单读取超时，未能核实。") from exc
        except (ValueError, TypeError, KeyError, AttributeError, HTTPException) as exc:
            raise LibraryError("客户端清单格式无法核实，请核对程序版本。") from exc
