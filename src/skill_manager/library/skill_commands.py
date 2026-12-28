"""Recognize a small, literal subset of recorded commands. Never invoke a shell."""

import ast
import re
from pathlib import PureWindowsPath

from .experience import READ, SCRIPT

SHELLS = {"powershell", "pwsh", "bash", "sh", "zsh"}
# App Server renders a quoted argument vector as one line, with escaped slashes/quotes.
WRAPPER = re.compile(
    r"""^("[^"]+"|'[^']+'|\S+)\s+(?:-(?:NoProfile|NoLogo|NonInteractive)\s+)*"""
    r"""-(?:Command|c|lc)\s+(.+)$""",
    re.I | re.S,
)
READERS = {"get-content", "cat", "type"}
INTERPRETERS = {"python", "python3", "node", "pwsh", "powershell", "bash", "sh"}
HEADER_NAME = re.compile(r"""(?im)^[ \t]*name[ \t]*:[ \t]*["']?([\w.-]+)["']?[ \t\r]*$""")
HEADER_ONLY = re.compile(
    r"(?i)(?:^|\s)-(?:First|TotalCount|Head)(?:\s+|:\s*)(?:[0-9]|1[0-6])\b|"
    r"(?:^|\s)-Tail\b|\|\s*(?:Measure-Object|Select-String|(?:Select-Object|select)\s+-(?:Index|Skip|Last)|rg|grep)\b"
)
READ_PREFIX = re.compile(r"(?i)\|\s*(?:Select-Object|select)\s+-First\s+\d+\s*$")
TOKEN = re.compile(r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s,'"|;]+|,)""")


def executable(name):
    return PureWindowsPath(name.strip("\"'")).name.casefold().removesuffix(".exe")


def shell_text(cmd):
    """Prefer actual argv when available. Unwrap only a recognized shell."""
    if isinstance(cmd, list):
        if not cmd or not all(isinstance(s, str) for s in cmd):
            return ""
        if (
            len(cmd) >= 3
            and executable(cmd[0]) in SHELLS
            and cmd[-2].lower() in ("-command", "-c", "-lc")
        ):
            return cmd[-1].strip()
        if any(any(c in part for c in ("'", '"', "\n", ";", "|", "&")) for part in cmd):
            return ""
        return " ".join(f'"{part}"' if " " in part else part for part in cmd)
    if not isinstance(cmd, str) or len(cmd) > 65536:
        return ""
    text = cmd.strip()
    match = WRAPPER.fullmatch(text)
    if match and executable(match[1]) in SHELLS:
        text = match[2]
        if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
            text = text[1:-1]
            if match[2][0] == '"':
                text = re.sub(r'\\(["\\])', r"\1", text)
    return text


def statements(text):
    """Split top-level commands without reading strings or source-code examples as commands."""
    if not text or len(text) > 65536 or any(s in text for s in ("@'", '@"', "<#", "<<")):
        return []
    parts = []
    start, quote, depth = 0, "", 0
    comment = False
    for i, ch in enumerate(text):
        if comment:
            if ch == "\n":
                comment = False
                start = i + 1
        elif quote:
            if ch == quote:
                quote = ""
        elif ch == "#" and not depth and (i == 0 or text[i - 1].isspace()):
            parts.append(text[start:i].strip())
            comment = True
        elif ch in "\"'":
            quote = ch
        elif ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
            if depth < 0:
                return []
        elif not depth and ch in ";\n":
            parts.append(text[start:i].strip())
            start = i + 1
    if quote or depth:
        return []
    if not comment:
        parts.append(text[start:].strip())
    return [part for part in parts if part]


def pytest_entry(code):
    """Recognize 'raise SystemExit(pytest.main(...))' without running any history."""
    if len(code) > 4096 or "pytest.main" not in code or "--co" in code:
        return False
    try:
        body = ast.parse(code).body
    except (ValueError, SyntaxError, RecursionError):
        return False
    if not any(
        isinstance(stmt, ast.Import)
        and any(name.name == "pytest" and not name.asname for name in stmt.names)
        for stmt in body
    ):
        return False
    end = body[-1]
    exit_call = end.exc if isinstance(end, ast.Raise) else None
    if (
        isinstance(exit_call, ast.Call)
        and isinstance(exit_call.func, ast.Name)
        and exit_call.func.id == "SystemExit"
        and len(exit_call.args) == 1
    ):
        run = exit_call.args[0]
        return (
            isinstance(run, ast.Call)
            and isinstance(run.func, ast.Attribute)
            and run.func.attr == "main"
            and isinstance(run.func.value, ast.Name)
            and run.func.value.id == "pytest"
        )
    return False


def invoked_check(part):
    """Identify a literal entry point, never a mention inside a command argument."""
    if not part or part[0] in "\"'" or any(c in part for c in ("\n", "||", chr(96))):
        return None
    raw = [m[0].strip("\"'") for m in TOKEN.finditer(part)]
    args = [x.casefold() for x in raw]
    if args[:1] == ["&"]:
        args = args[1:]
    if (
        not args
        or len(args) > 256
        or {"--help", "-h", "--version", "--collect-only", "--collect", "--co"} & set(args)
    ):
        return None
    name = executable(args.pop(0)).removesuffix(".cmd")
    if name in ("poetry", "uv", "pipenv") and args[:1] == ["run"] and len(args) >= 2:
        name = executable(args[1])
        args = args[2:]
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?|py|\$py(?:thon)?", name):
        while args and args[0] in {"-b", "-u", "-i", "-s", "-e", "-3"}:
            args.pop(0)
        if args[:1] == ["-c"] and len(args) == 2 and pytest_entry(raw[-1]):
            return "自动化测试"
        if args[:1] == ["-m"] and len(args) >= 2:
            name, args = args[1], args[2:]
        elif args and executable(args[0]) in {"build_desktop.py", "build_release.py"}:
            return "构建"
        else:
            return None
    if name in {"npm", "pnpm", "yarn", "bun"}:
        if args[:1] == ["run"]:
            args = args[1:]
        if args:
            return {"test": "自动化测试", "lint": "静态检查", "build": "构建"}.get(args[0])
    if name == "npx" and args:
        name, args = args[0], args[1:]
    if name in {"pytest", "py.test", "unittest", "vitest", "jest"}:
        return "自动化测试"
    if name == "ruff" and (args[:1] == ["check"] or (args[:1] == ["format"] and "--check" in args)):
        return "静态检查"
    if name in {"eslint", "mypy", "pyright", "pylint"}:
        return "静态检查"
    if name == "pyinstaller" and args:
        return "构建"
    return None


def reachable_parts(cmd):
    for part in statements(shell_text(cmd)):
        if re.match(r"(?i)^(?:exit|return|throw|break|continue)\b", part):
            break
        yield part


def check_signals(items):
    signals = {
        invoked_check(part)
        for item in items
        if item.get("type") == "commandExecution"
        and item.get("status") == "completed"
        and item.get("success") is not False
        and item.get("exitCode") == 0
        for part in reachable_parts(item.get("command"))
    }
    return [label for label in ("自动化测试", "静态检查", "构建") if label in signals]


def paths(statement):
    if READ_PREFIX.search(statement) and not HEADER_ONLY.search(statement):
        statement = READ_PREFIX.sub("", statement)
    if any(c in statement for c in ("|", ">", "<", "&&", "\n", chr(96))) or HEADER_ONLY.search(
        statement
    ):
        return
    args = [m[0].strip("\"'") for m in TOKEN.finditer(statement)]
    if len(args) < 2 or len(args) > 256:
        return
    call = args[0] == "&"
    if call:
        args = args[1:]
    tool = executable(args[0])
    if tool not in READERS | INTERPRETERS:
        if call and not any(c in args[0] for c in "$*?"):
            yield args[0], SCRIPT
        return
    kind = READ if tool in READERS else SCRIPT
    i = 1
    while i < len(args):
        flag = args[i].casefold()
        if flag in {
            "-literalpath",
            "-path",
            "-file",
            "-raw",
            "-b",
            "-noprofile",
            "-noninteractive",
        }:
            i += 1
        elif flag in {"-encoding", "-first", "-totalcount", "-head"}:
            i += 2
        elif flag.startswith("-"):
            return
        else:
            break
    while i < len(args):
        value = args[i]
        if not value or any(c in value for c in "$*?") or value.startswith("-"):
            return
        yield value, kind
        if kind == SCRIPT or i + 1 == len(args) or args[i + 1] != ",":
            return
        i += 2


def literal_evidence(item):
    """A successful batch alone doesn't establish that each file read succeeded."""
    text = shell_text(item.get("command"))
    if not re.search(r"(?i)skill\.md|[/\\](?:scripts|references?|assets|templates)[/\\]", text):
        return
    parts = statements(text)
    names = None
    output = item.get("aggregatedOutput")
    if not isinstance(output, str):
        output = ""
    for part in reachable_parts(text):
        for path, kind in paths(part):
            if kind == READ and (len(parts) > 1 or "," in part):
                if names is None:
                    names = {s.casefold() for s in HEADER_NAME.findall(output[:262144])}
                yield path, kind, names
            elif kind == SCRIPT and len(parts) > 1 and not output.strip():
                continue
            else:
                yield path, kind, None
