"""Turn individual checks into a project-scoped queue without losing their evidence."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .diagnostics import Issue, Unit, in_package

PRIORITIES = ("优先处理", "需要核对", "可优化", "未核实")
IMPACT = {
    "missing": "指令明确链接了包内文件。执行到这一步时可能无法读取所需内容。",
    "collision": "清单中同时启用了同名的不同版本，任务可能使用与预期不同的指令或资源。",
    "client-ambiguity": "客户端可能从多个目录读取不同内容。安装成功也可能调用到另一份副本。",
    "client-alias": "Qoder 的清单入口可能使用目录名。按声明名查找时可能遗漏该项。",
    "listed-duplicate": "清单确认同名来源同时启用。部分来源无法读取完整内容，差异未知。",
    "package": "文件结构或内容与预期不符，可能影响加载或后续同步。",
    "dependency": "依赖检查只覆盖管理器所在环境。运行技能的终端可能使用不同配置。",
    "skill-dependency": "当前清单未确认所引用的技能可用，相关步骤可能需要手动处理。",
    "cycle": "引用形成回路。只有沿这些引用反复调用才会产生递归。",
    "resource": "文本提到了相同资源。只有并发占用同一端口或写入同一位置时才可能发生冲突。",
    "instruction": "指令措辞有分歧，需结合各自前提判断是否会影响同一任务。",
    "exact": "文件指纹一致。跨平台分发可能需要保留多份，重复本身不会损坏文件。",
    "variants": "同名副本的内容不同，同步或更新时可能覆盖本地定制。",
    "near": "两份正文有较多共同用词，仍可能承担不同任务。",
    "trigger": "描述用词重合，可能匹配相似任务。实际调用取决于上下文。",
    "metadata": "名称或描述不完整，可能影响发现或匹配。",
    "scan": "本次检查未完整覆盖该目录，清单和问题数可能偏少。",
    "possible": "正文提到路径，尚不能确定它是输入文件、输出位置还是示例。",
    "external": "路径超出包内静态检查范围，当前无法判断文件是否存在。",
    "limit": "超出检查上限的引用仍需人工核对。",
    "path": "本机无法读取该路径，文件是否存在尚未确定。",
}


def priority(report, issue):
    if issue.level == "未核实":
        return 3
    if issue.level == "建议":
        return 2
    if issue.level == "严重" or (
        issue.rule in ("missing", "collision", "skill-dependency")
        and not report.warning
        and all(report.units[k].active for k in issue.ids)
    ):
        return 0
    return 1


def order(report, issue):
    return (
        priority(report, issue),
        issue.level != "严重",
        not any(report.units[k].active for k in issue.ids),
        not issue.missing,
        issue.rule != "collision",
        issue.title,
        tuple(report.units[k].name.casefold() for k in issue.ids),
        issue.missing,
        issue.identity,
    )


def rationale(report, issue):
    if issue.level == "未核实":
        return "证据不足，单独列出"
    if issue.level == "严重":
        return "技能包本身存在异常"
    if issue.level == "建议":
        return "尚未发现明确阻断"
    if priority(report, issue) == 0:
        return "涉及当前项目已启用的来源"
    if issue.rule in ("resource", "instruction", "cycle"):
        return "仅从文本推断，需核对运行条件"
    if issue.rule == "dependency":
        return "需核对实际运行环境"
    if issue.ids and not any(report.units[k].active for k in issue.ids):
        return "未确认当前项目启用了该来源"
    return "需要进一步确认影响范围"


def donors(report, issue):
    if issue.rule != "missing" or not issue.missing:
        return []
    target = report.units[issue.ids[0]]
    if (
        target.managed
        or target.readonly
        or target.problem
        or not target.digest
        or not target.manifest
    ):
        return []
    result = []
    for other in report.units.values():
        if (
            other.uid == target.uid
            or other.name != target.name
            or not other.digest
            or other.problem
            or other.manifest != target.manifest
        ):
            continue
        try:
            path = in_package(other.source, issue.missing)
            if path and path.is_file():
                result.append(other)
        except (OSError, RuntimeError, ValueError):
            continue
    return sorted(result, key=lambda u: str(u.path))


def batch_reason(target, relative, candidates):
    """Only uncomplicated, unambiguous document/resource copies qualify for a batch."""
    if target.managed:
        return "已由仓库管理，请检查快照和同步状态。"
    if target.readonly:
        return "该来源只读，请在原目录或上游维护。"
    if not candidates:
        return "未找到主文件逐字节一致且含该文件的可用副本。"
    if len(candidates) > 1:
        return f"有 {len(candidates)} 份候选来源，请单项预览并指定来源。"
    path = Path(relative)
    if "scripts" in (part.casefold() for part in path.parts) or path.suffix.lower() not in {
        ".md",
        ".txt",
        ".csv",
        ".json",
        ".yaml",
        ".yml",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".pdf",
    }:
        return "脚本或其他类型文件需要单项预览并确认。"
    return ""


@dataclass
class Case:
    issues: list[Issue]
    ids: list[str]
    names: str
    candidates: list[Unit]
    blocked: str

    @property
    def primary(self):
        return self.issues[0]

    @property
    def batchable(self):
        return bool(self.candidates) and not self.blocked

    def matches(self, term):
        return term in self.names.casefold() or any(
            term in " ".join([i.title, i.evidence, i.advice, *i.ids]).casefold()
            for i in self.issues
        )


def cases(report, ignored=(), *, suppressed=False):
    """Fold pairwise evidence only within the same disposition and affected skill."""
    issues = [i for i in report.issues if (i.signature in ignored) == suppressed]
    colliding = {tuple(i.ids) for i in issues if i.rule == "collision"}
    grouped = {}
    for i in sorted(issues, key=lambda i: order(report, i)):
        key = (i.identity,)
        if i.rule in ("collision", "variants", "listed-duplicate", "exact"):
            u = report.units[i.ids[0]]
            rule = "collision" if i.rule == "variants" and tuple(i.ids) in colliding else i.rule
            key = (rule, u.name.casefold(), u.digest if rule == "exact" else "", i.level)
        grouped.setdefault(key, []).append(i)
    result = []
    for group in grouped.values():
        first = group[0]
        ids = list(dict.fromkeys(k for i in group for k in i.ids))
        names = " / ".join(dict.fromkeys(report.units[k].name for k in ids))
        choices = donors(report, first)
        reason = batch_reason(report.units[ids[0]], first.missing, choices) if first.missing else ""
        result.append(Case(group, ids, names or "扫描提示", choices, reason))
    return result
