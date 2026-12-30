"""Local diagnostics for physical SKILL.md copies. Treat package text as data."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from itertools import combinations
from math import sqrt
from pathlib import Path
from urllib.parse import unquote

import yaml

from .availability import Snapshot, unregistered
from .packages import Package, component, inspect_copy, key_for, linked, plugin_path
from .paths import children, io_path
from .platforms import OPEN, QODER, entry_names, location, overlap
from .storage import protected

DUPLICATE = "重复技能"
CONFLICT = "技能冲突"
INVALID = "失效检查"
LEVELS = ("严重", "警告", "建议", "未核实")
STOP = set(
    "the and for that use this with when from should skill skills user task tasks any your into you are only all will also how can using used must not".split()
)
TOKEN = re.compile(r"[a-z0-9][a-z0-9+#]{1,}|[\u4e00-\u9fff]+")
MARKDOWN = re.compile(r"(?<!\\)\[[^\[\]]*\]\(\s*")
LINK_END = re.compile(r"""(?:\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\([^()]*\)))?\s*\)""")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60)[^\x60]*?\1(?!\x60)")
RESOURCE = re.compile(
    r"(?<![\w:/.-])(?:\./)?(?:references|scripts|assets|templates|agents)/[\w./-]+", re.I
)
REQUIREMENTS = re.compile(r"(?:^|\s)(?:\$|skill:)([a-z0-9][-a-z0-9_]{1,80})(?=[^\w-]|$)")
PORT = re.compile(r"(?:--port[= ]|localhost:|127\.0\.0\.1:|端口[ :：]+)(\d{2,5})\b", re.I)
WRITE = re.compile(
    r"(?:write to|save to|写入|保存到|输出到)\s*[\x60\"']?([~./\w:-]+\.[a-z0-9]+)", re.I
)
INSTRUCTIONS = [
    ("网络访问", r"network|联网|internet|online|在线搜索"),
    ("React", r"\breact\b"),
    ("用户确认", r"confirm(?:ation)?|用户确认|征得同意"),
    ("Playwright", r"playwright"),
]
NEGATIVE = re.compile(r"never|do not|must not|禁止|严禁|不要|不得|无需|不允许|without", re.I)
POSITIVE = re.compile(r"must|always|required|必须|务必|始终|强制", re.I)


def tokens(text):
    result = Counter()
    for word in TOKEN.findall(text.casefold()[:32000]):
        if word[0] >= "\u4e00":
            result.update(word[i : i + 2] for i in range(len(word) - 1))
        elif word not in STOP:
            result[word] += 1
    return result


def cosine(a, b):
    if not a or not b:
        return 0.0
    return sum(a[k] * b[k] for k in a.keys() & b.keys()) / sqrt(
        sum(x * x for x in a.values()) * sum(x * x for x in b.values())
    )


def list_of(value):
    return (
        [value]
        if isinstance(value, str)
        else [s for s in value if isinstance(s, str)]
        if isinstance(value, list)
        else []
    )


@dataclass
class Unit:
    path: Path
    source: Path
    owner: str
    name: str
    version: str
    digest: str
    state: str
    description: str = ""
    body: str = ""
    header: dict = field(default_factory=dict)
    problem: str = ""
    readonly: bool = False
    managed: bool = False
    warehouse: bool = False
    listing: bool = False
    manifest: str = ""

    @property
    def active(self):
        return self.state == "已启用"

    @property
    def uid(self):
        return "warehouse:" + self.owner if self.warehouse else os.path.normcase(str(self.path))

    @property
    def code(self):
        if self.listing or (self.managed and not self.digest):
            return ""
        return self.digest or hashlib.sha256(self.body.encode()).hexdigest()

    @property
    def suppression_key(self):
        # Unreadable copies have no content digest. An old decision must not
        # follow a different skill when a host reuses both installation paths.
        return (self.code or key_for("unverified", self.name, self.version)) + self.state

    def summary(self):
        return dict(
            name=self.name,
            path=str(self.path),
            version=self.version,
            digest=self.code,
            state=self.state,
        )


def read_unit(path, source, owner, pkg: Package, state, **flags):
    unit = Unit(
        path, source, owner, pkg.name, pkg.version, pkg.digest, state, pkg.description, **flags
    )
    doc = io_path(source) / "SKILL.md"
    try:
        if linked(source) or linked(doc) or io_path(source).resolve() != io_path(source):
            unit.problem = "技能路径包含链接，跳过内容检查"
        elif doc.stat().st_size > 1024 * 1024:
            unit.problem = "SKILL.md 超过 1 MB"
        else:
            raw = doc.read_bytes()
            unit.manifest = hashlib.sha256(raw).hexdigest()
            unit.body = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            m = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", unit.body, re.S)
            if m:
                fields = yaml.safe_load(m[1])
                if isinstance(fields, dict):
                    unit.header = fields
            elif not plugin_path(path):
                unit.problem = "缺少 YAML 文件头"
    except (OSError, ValueError, yaml.YAMLError, RuntimeError) as exc:
        unit.problem = f"无法读取 SKILL.md · {exc}"
    return unit


def warehouse_unit(path, owner, expected):
    pkg, problem = inspect_copy(path, expected, warehouse=True)
    return read_unit(
        path, path, owner, pkg, "仅仓库", managed=True, warehouse=True, problem=problem
    )


def listed_unit(path, owner, snapshot):
    """A host can still enable a source whose platform scan has been turned off."""
    if path in snapshot.names and snapshot.entries.get(path):
        return Unit(
            path, path, owner, snapshot.names[path], "", "", "已启用", readonly=True, listing=True
        )


def inventory(lib, rows, snapshot: Snapshot, project=None):
    snapshot = snapshot.for_project(project)
    units = {}
    for row in rows:
        for rid, leaf in row.targets.items():
            root = lib.roots[rid]
            path = Path(root["path"]) / leaf
            state = snapshot.status(path)
            if plugin_path(path) and state != "已启用":
                continue
            status = row.status[rid]
            if status in ("已停用", "离线"):
                if listed := listed_unit(path, row.key, snapshot):
                    units[listed.uid] = listed
                continue
            pkg, problem = row.copies.get(rid, (row.pkg, ""))
            unit = read_unit(
                path,
                path,
                row.key,
                pkg,
                state,
                problem=problem,
                managed=row.managed,
                readonly=row.readonly or root["readonly"],
            )
            units[unit.uid] = unit
        if not row.targets and row.managed:
            unit = warehouse_unit(row.folder, row.key, row.pkg)
            units[unit.uid] = unit
    # Same identity in the home inspector, profile checks and full diagnostics.
    # A listing outside the project does not authorize a new filesystem scan.
    observed = [row for row in rows if row.observed and row.folder in snapshot.entries]
    for row in observed or unregistered(lib.roots, rows, snapshot, project):
        if row.observed == "项目发现":
            unit = read_unit(
                row.folder, row.folder, row.key, row.pkg, snapshot.status(row.folder), readonly=True
            )
        elif not (unit := listed_unit(row.folder, row.key, snapshot)):
            continue
        units[unit.uid] = unit
    for root in lib.roots.values():
        base = Path(root["path"])
        if not root["active"] or protected(base) or linked(base) or not io_path(base).is_dir():
            continue
        try:
            for path in children(base):
                if (
                    path.name.startswith(".")
                    or linked(path)
                    or not io_path(path).is_dir()
                    or (io_path(path) / "SKILL.md").exists()
                    or not any(
                        (io_path(path) / k).is_dir()
                        for k in ("references", "scripts", "agents", "assets")
                    )
                ):
                    continue
                unit = Unit(
                    path,
                    path,
                    str(path),
                    path.name,
                    "",
                    "",
                    "未核实",
                    readonly=True,
                    problem="疑似技能目录，缺少 SKILL.md",
                )
                units.setdefault(unit.uid, unit)
        except OSError:
            continue
    return units


@dataclass
class Issue:
    rule: str
    category: str
    level: str
    title: str
    ids: list[str]
    evidence: str
    advice: str
    identity: str
    signature: str
    missing: str = ""


@dataclass
class Report:
    units: dict[str, Unit]
    issues: list[Issue] = field(default_factory=list)
    warning: str = ""
    project: Path | None = None

    def add(self, rule, category, level, title, subjects, evidence, advice, anchor="", missing=""):
        ids = sorted(u.uid for u in subjects)
        identity = key_for(rule, *ids, anchor)
        signature = key_for(identity, *(self.units[k].suppression_key for k in ids), evidence)
        self.issues.append(
            Issue(rule, category, level, title, ids, evidence, advice, identity, signature, missing)
        )

    def serialize(self, label="手动检查"):
        report = dict(
            label=label,
            warning=self.warning,
            units={k: v.summary() for k, v in self.units.items()},
            issues=[asdict(issue) for issue in self.issues],
        )
        if self.project:
            report["project"] = str(self.project)
        return report


def compare(previous, current):
    def describe(issue, units):
        names = " / ".join(dict.fromkeys(units[k]["name"] for k in issue["ids"]))
        return " · ".join(
            x for x in (issue.get("level"), names, issue["title"], issue["evidence"]) if x
        )

    old = previous.get("units", {})
    new = current["units"]
    old_issues = {i["identity"]: i for i in previous.get("issues", [])}
    new_issues = {i["identity"]: i for i in current["issues"]}
    return {
        "新增来源": [new[k]["path"] for k in sorted(new.keys() - old.keys())],
        "移除来源": [old[k]["path"] for k in sorted(old.keys() - new.keys())],
        "内容变化": [
            new[k]["path"]
            for k in sorted(new.keys() & old.keys())
            if any(
                new[k].get(field) != old[k].get(field) for field in ("digest", "name", "version")
            )
        ],
        "状态变化": [
            f"{new[k]['path']}  ·  {old[k]['state']} → {new[k]['state']}"
            for k in sorted(new.keys() & old.keys())
            if new[k]["state"] != old[k]["state"]
        ],
        "新增问题": [
            describe(new_issues[k], new) for k in sorted(new_issues.keys() - old_issues.keys())
        ],
        "不再检出": [
            describe(old_issues[k], old) for k in sorted(old_issues.keys() - new_issues.keys())
        ],
    }


def render_delta(delta):
    labels = {"新增问题": "新增提示"}
    return (
        "\n\n".join(
            f"{labels.get(title, title)}  {len(items)}\n" + "\n".join(items)
            for title, items in delta.items()
            if items
        )
        or "来源、内容指纹、启用状态和诊断结果均无变化。"
    )


def markdown_links(line):
    """Walk balanced destinations and quoted titles without guessing a truncated path."""
    offset = 0
    while start := MARKDOWN.search(line, offset):
        begin = offset = start.end()
        if line.startswith("<", begin):
            stop = line.find(">", begin + 1)
            if stop < 0:
                break
            dest = line[begin + 1 : stop]
            offset = stop + 1
        else:
            depth = 0
            while offset < len(line):
                ch = line[offset]
                if ch == "\\" and line[offset + 1 : offset + 2] in ("(", ")"):
                    offset += 2
                    continue
                if not depth and ch == ")":
                    break
                if not depth and ch.isspace():
                    if LINK_END.match(line, offset):
                        break
                    while offset < len(line) and line[offset].isspace():
                        offset += 1
                    continue
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                offset += 1
            dest = re.sub(r"\\([()])", r"\1", line[begin:offset])
        if end := LINK_END.match(line, offset):
            offset = end.end()
            yield start.start(), offset, dest


def markdown_targets(line):
    # Inline examples are not an instruction to materialize a file.
    for _, _, dest in markdown_links(INLINE_CODE.sub("", line)):
        if not re.match(r"^(?:https?:|ftp:|data:|//|#|mailto:)", dest, re.I):
            yield unquote(dest.split("#", 1)[0].split("?", 1)[0])


def references(line):
    yield from markdown_targets(line)
    remaining = []
    cursor = 0
    for start, cursor_next, _ in markdown_links(line):
        remaining.append(line[cursor:start])
        cursor = cursor_next
    remaining.append(line[cursor:])
    for token in RESOURCE.findall(" ".join(remaining)):
        token = token.rstrip(".,")
        if Path(token).suffix and not token.endswith("/"):
            yield token


def prose(u):
    fence = ""
    comment = False
    for n, line in enumerate(u.body.splitlines(), 1):
        marker = re.match(r"^\s*(\x60{3,}|~{3,})", line)
        if marker and not comment:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not line[marker.end() :].strip():
                fence = ""
            continue
        if fence:
            continue
        # Keep line numbers and any real instructions beside a hidden example.
        if not comment and "<!--" in line:
            line = INLINE_CODE.sub(lambda m: m[0].replace("<!--", "    "), line)
        if comment or "<!--" in line:
            parts = []
            start = 0
            while (end := line.find("-->" if comment else "<!--", start)) >= 0:
                if not comment:
                    parts.append(line[start:end])
                start = end + (3 if comment else 4)
                comment = not comment
            if not comment:
                parts.append(line[start:])
            line = " ".join(parts)
        yield n, line


def safe_relative(path):
    return (
        bool(path)
        and not path.startswith(("/", "\\", "~"))
        and ":" not in path
        and not Path(path).is_absolute()
        and ".." not in path.replace("\\", "/").split("/")
        and not any(c in path for c in ("$", "*", "{", "}", "<", ">", "\0"))
    )


def reference_key(dest):
    return os.path.normcase(os.path.normpath(dest)) if safe_relative(dest) else dest


def in_package(root, relative):
    if not safe_relative(relative):
        return None
    root = io_path(root)
    p = root
    parts = Path(relative).parts
    for index, part in enumerate(parts):
        p = p / component(part)
        if linked(p):
            return None
        if index < len(parts) - 1 and p.exists() and not p.is_dir():
            raise NotADirectoryError(str(p))
    return p if p.resolve().is_relative_to(root) else None


def check_files(report, u):
    if u.problem:
        level = "未核实" if "链接" in u.problem else "警告" if u.problem == "本地修改" else "严重"
        report.add(
            "package",
            INVALID,
            level,
            "技能包需要检查",
            [u],
            u.problem,
            "检查安装位置，比较本地修改或从可信快照恢复。",
        )
    if not u.body:
        return
    if not u.header.get("name") or not u.description:
        report.add(
            "metadata",
            INVALID,
            "建议",
            "名称或触发描述不完整",
            [u],
            "SKILL.md 缺少 name 或 description",
            "核实宿主格式要求，补充明确的触发说明。",
        )
    seen = set()
    linked_files = {}
    for n, line in prose(u):
        for dest in markdown_targets(line):
            linked_files.setdefault(reference_key(dest), (dest, n))
    for n, line in prose(u):
        for dest in references(line):
            key = reference_key(dest)
            if not dest or key in seen:
                continue
            seen.add(key)
            explicit = key in linked_files
            dest, evidence_line = linked_files.get(key, (dest, n))
            if len(seen) > 300:
                report.add(
                    "limit",
                    INVALID,
                    "未核实",
                    "引用过多",
                    [u],
                    "只检查前 300 个引用",
                    "请拆分或人工核对。",
                )
                break
            try:
                target = in_package(u.source, dest)
                if target is None:
                    report.add(
                        "external",
                        INVALID,
                        "未核实",
                        "包外引用或动态路径",
                        [u],
                        f"SKILL.md 第 {evidence_line} 行  {dest}",
                        "确认路径适用于目标环境。",
                        dest,
                    )
                elif not target.exists() and not explicit:
                    report.add(
                        "possible",
                        INVALID,
                        "未核实",
                        "文中提到的路径不在包内",
                        [u],
                        f"SKILL.md 第 {n} 行  {dest}",
                        "可能是工程路径、输出文件或示例。确认工作目录后再判断。",
                        dest,
                    )
                elif not target.exists():
                    report.add(
                        "missing",
                        INVALID,
                        "警告",
                        "引用文件缺失",
                        [u],
                        f"SKILL.md 第 {evidence_line} 行  {dest}",
                        "核实该引用是否必需。若有主文件相同的完整副本，可先预览再补齐。",
                        dest,
                        dest,
                    )
            except (OSError, ValueError):
                report.add(
                    "path",
                    INVALID,
                    "未核实",
                    "路径无法检查",
                    [u],
                    f"SKILL.md 第 {n} 行  {dest}",
                    "检查引用格式与访问权限。",
                    dest,
                )
        if len(seen) > 300:
            break
    meta = u.header.get("metadata", {})
    requirements = u.header.get(
        "requires", meta.get("requires", {}) if isinstance(meta, dict) else {}
    )
    if not isinstance(requirements, dict):
        requirements = {}
    for key in ("bins", "tools", "env", "mcp"):
        for item in list_of(requirements.get(key))[:50]:
            if not re.fullmatch(r"[\w.+-]{1,100}", item):
                continue
            if key == "env":
                if os.environ.get(item):
                    continue
                note = "当前进程缺少环境变量"
            elif key == "mcp":
                note = "需在目标宿主核对 MCP 服务"
            else:
                if shutil.which(item):
                    continue
                note = "当前 PATH 未找到命令"
            report.add(
                "dependency",
                INVALID,
                "未核实" if key == "mcp" else "警告",
                note,
                [u],
                f"requires.{key} · {item}",
                "确认目标平台的运行环境。检查不会执行命令或显示环境变量的值。",
                key + item,
            )
    return list_of(requirements.get("skills"))


def signals(u):
    instructions = {}
    resources = {}
    deps = {}
    for i, line in prose(u):
        if line.startswith(("description:", "name:")):
            continue
        for dep in REQUIREMENTS.findall(line):
            deps[dep] = i
        for port in PORT.findall(line):
            resources["端口 " + port] = i
        for dest in WRITE.findall(line):
            resources["文件 " + dest] = i
        if not (NEGATIVE.search(line) or POSITIVE.search(line)):
            continue
        for topic, pattern in INSTRUCTIONS:
            if re.search(pattern, line, re.I):
                instructions[topic] = (not bool(NEGATIVE.search(line)), i, line.strip()[:155])
        if re.search("中文|chinese", line, re.I) and not NEGATIVE.search(line):
            instructions["输出语言"] = (True, i, line.strip()[:155])
        elif re.search("英文|english", line, re.I) and not NEGATIVE.search(line):
            instructions["输出语言"] = (False, i, line.strip()[:155])
    return instructions, resources, deps


def pair_checks(report, a, b, features):
    if a.owner == b.owner and a.digest and a.digest == b.digest:
        return
    pair = [a, b]
    same = a.name.casefold() == b.name.casefold()
    active = a.active and b.active
    if a.path == b.path:
        return
    if a.listing or b.listing or (same and (not a.digest or not b.digest)):
        if same and active:
            report.add(
                "listed-duplicate",
                CONFLICT,
                "警告",
                "同名来源同时启用，内容未核实",
                pair,
                "部分同名来源缺少整包指纹，无法比较完整文件。",
                "在「当前项目」查看全部同名来源，或登记目录后比较。",
            )
        return
    da, ba, ia, ra = features[a.uid]
    db, bb, ib, rb = features[b.uid]
    if a.digest and a.digest == b.digest:
        report.add(
            "exact",
            DUPLICATE,
            "建议",
            "整包内容相同",
            pair,
            f"完整指纹一致  {a.digest[:12]}  ·  " + ("同时启用" if active else "未确认同时启用"),
            "核实是否为跨平台分发。可为当前项目只保留一份启用。",
        )
        return
    if same:
        version = f"{a.version or '未标版本'} / {b.version or '未标版本'}"
        report.add(
            "variants",
            DUPLICATE,
            "警告" if active else "建议",
            "同名来源存在差异",
            pair,
            f"版本 {version}  ·  "
            + ("主文件一致，附属文件有差异" if a.body and a.body == b.body else "请比较具体内容"),
            "比较主指令、脚本及参考文件，保留需要的定制。",
        )
        if active:
            report.add(
                "collision",
                CONFLICT,
                "警告",
                "同名不同内容同时启用",
                pair,
                version + "  ·  两个不同路径都出现在当前启用清单中",
                "比较来源后，在 CLI 启动方案中选择所需的版本。清单无法证明实际调用顺序。",
            )
    elif len(ba.keys() & bb.keys()) >= 16:
        similarity = cosine(ba, bb)
        if similarity >= 0.83:
            report.add(
                "near",
                DUPLICATE,
                "建议",
                "指令正文相近",
                pair,
                f"本地词频余弦相似度 {similarity:.0%}，可能共用模板",
                "核对适用范围、独有步骤和输出，保留互补能力。",
            )
    if not active:
        return
    shared = da.keys() & db.keys()
    overlap = cosine(da, db)
    if not same and len(shared) >= 3 and overlap >= 0.50:
        report.add(
            "trigger",
            CONFLICT,
            "建议",
            "触发条件可能重叠",
            pair,
            f"描述相似度 {overlap:.0%}  ·  共同词  " + ", ".join(sorted(shared)[:8]),
            "用实际任务模拟匹配，检查是否需要缩小描述中的适用范围。",
        )
    for key in sorted(ra.keys() & rb.keys()):
        report.add(
            "resource",
            CONFLICT,
            "警告",
            "可能共用写入位置或端口",
            pair,
            f"{key}  ·  SKILL.md 第 {ra[key]} / {rb[key]} 行",
            "核对运行目录、端口和是否会同时执行。",
            key,
        )
    if not same and (len(shared) < 3 or overlap < 0.40):
        return
    for topic in sorted(ia.keys() & ib.keys()):
        sign1, n1, line1 = ia[topic]
        sign2, n2, line2 = ib[topic]
        if sign1 != sign2:
            report.add(
                "instruction",
                CONFLICT,
                "警告",
                "疑似相反指令 · " + topic,
                pair,
                f"{a.name} 第 {n1} 行  {line1}\n{b.name} 第 {n2} 行  {line2}",
                "核对两条指令的前提是否相同。仅在同一任务中同时适用才构成冲突。",
                topic,
            )


def client_checks(report, home):
    """Surface mixed versions even when no Codex runtime evidence exists."""
    groups = defaultdict(list)
    for u in sorted(report.units.values(), key=lambda item: item.uid):
        if u.warehouse or u.listing or not u.digest or not u.body:
            continue
        scope = location(u.path.parent, home)
        if not scope:
            continue
        alias = u.path.name
        if scope.relative == Path(".qoder/skills") and alias != u.name:
            report.add(
                "client-alias",
                INVALID,
                "建议",
                "Qoder 的目录名与技能声明不同",
                [u],
                f"技能声明  {u.name}  ·  目录名  {alias}\n{u.path}",
                "用 qodercli skills list 按 Location 核对入口。保留原目录，避免丢失启停设置。",
            )
        keys = {key for client in scope.clients for key in entry_names(client, u.name, alias)}
        for key in sorted(keys):
            groups[key].append((u, scope))
    reported = set()
    for copies in groups.values():
        for (a, left), (b, right) in combinations(copies, 2):
            pair = (a.uid, b.uid)
            if pair in reported or a.digest == b.digest:
                continue
            clients = []
            shared = set()
            for host in overlap(left, right):
                keys = entry_names(host, a.name, a.path.name) & entry_names(
                    host, b.name, b.path.name
                )
                if keys:
                    clients.append(host)
                    shared.update(keys)
            if not clients:
                continue
            reported.add(pair)
            name = a.name if a.name.casefold() == b.name.casefold() else sorted(shared)[0]
            explanation = (
                "OpenCode 1 的选择可能随启动变化。"
                if OPEN in clients
                else "客户端可能只列出其中一个来源。"
            )
            if QODER in clients:
                explanation += "请按 Qoder 清单中的 Location 核对。"
            report.add(
                "client-ambiguity",
                CONFLICT,
                "警告",
                f"{' / '.join(clients)} 可能读取同名不同内容的技能 · {name}",
                [a, b],
                f"{a.path}  ·  {a.digest[:12]}\n{b.path}  ·  {b.digest[:12]}\n{explanation}",
                "先比较两个版本，取消多余的安装位置，或为不同用途设置不同技能名。"
                "仅停用管理器的目录扫描不会改变客户端选择。",
            )


def diagnose(units, warning="", errors=(), *, home=None):
    report = Report(units, warning=warning)
    features = {}
    names = defaultdict(list)
    links = {}
    for u in units.values():
        names[u.name.casefold()].append(u)
        declared = check_files(report, u) or []
        instructions, resources, dependencies = signals(u)
        dependencies.update({name: 0 for name in declared})
        links[u.uid] = dependencies
        body = re.sub(r"\A---\n.*?\n---\n", "", u.body, flags=re.S)
        features[u.uid] = (tokens(u.description), tokens(body), instructions, resources)
    for error in errors:
        report.add(
            "scan",
            INVALID,
            "未核实" if "离线" in error else "警告",
            "目录或清单读取异常",
            [],
            error,
            "检查文件头、目录连接和访问权限。",
            error,
        )
    # Align two-source evidence with the ordered paths in Issue.ids.
    for a, b in combinations(sorted(units.values(), key=lambda u: u.uid), 2):
        pair_checks(report, a, b, features)
    client_checks(report, home or Path.home())
    edges = defaultdict(set)
    for uid, dependencies in links.items():
        u = units[uid]
        for name, n in dependencies.items():
            matches = names[name.casefold()]
            targets = [t for t in matches if t.active]
            if not targets and not warning and u.active and (not n or matches or "-" in name):
                report.add(
                    "skill-dependency",
                    INVALID,
                    "警告" if not n else "建议",
                    "引用技能未确认启用",
                    [u],
                    f"{'第 ' + str(n) + ' 行' if n else 'requires.skills'} · {name}",
                    "核实是否是本任务必需的技能，检查项目方案和安装目录。",
                    name,
                )
            if u.active and len(targets) == 1:
                edges[uid].add(targets[0].uid)
    visited = set()
    stack = []

    def visit(uid):
        if uid in stack:
            cycle = stack[stack.index(uid) :]
            group = [units[k] for k in cycle]
            report.add(
                "cycle",
                CONFLICT,
                "警告",
                "技能存在循环引用",
                group,
                " → ".join(u.name for u in group + [group[0]]),
                "检查是否会递归调用，保留明确的终止条件。",
            )
        elif uid not in visited and len(stack) < 100:
            visited.add(uid)
            stack.append(uid)
            for k in sorted(edges[uid]):
                visit(k)
            stack.pop()

    for uid in sorted(units):
        visit(uid)
    report.issues.sort(key=lambda issue: (LEVELS.index(issue.level), issue.category, issue.title))
    return report


TASK_HINTS = {
    "网页": "web page frontend",
    "官网": "web website frontend",
    "界面": "interface ui",
    "网站": "web website",
    "前端": "frontend",
    "设计": "design",
    "无障碍": "accessibility",
    "审查": "review",
    "检查": "check review",
    "代码": "code",
    "浏览器": "browser",
    "表格": "excel spreadsheet",
    "电子表": "spreadsheet",
    "文档": "document",
    "幻灯片": "slides presentation",
    "演示": "presentation",
    "图片": "image",
    "建模": "modeling",
    "三维": "3d",
    "动画": "animation",
    "视频": "video",
    "游戏": "game",
    "可视化": "visualization chart",
    "图表": "chart",
    "预测": "forecast",
    "风电": "wind",
    "数据": "data",
    "统计": "statistics",
    "分析": "analysis",
    "日报": "daily report",
    "报告": "report",
    "研究": "research",
    "测试": "test testing",
    "调试": "debugging",
}


def simulate(report, task, active_only=True):
    query = tokens(task)
    for phrase, words in TASK_HINTS.items():
        if phrase in task:
            query.update(words.split())
    hits = []
    for u in report.units.values():
        if active_only and not u.active:
            continue
        terms = tokens(u.name + " " + u.description)
        shared = query.keys() & terms.keys()
        if shared:
            score = cosine(query, terms)
            hits.append((score, u, sorted(shared)))
    return sorted(hits, key=lambda h: -h[0])[:30]
