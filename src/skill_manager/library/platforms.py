"""Native discovery scopes. A possible search location is not an enabled skill."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

CLAUDE = "Claude Code"
OPEN = "OpenCode"
QODER = "Qoder"
CLIENTS = (CLAUDE, OPEN, QODER)


@dataclass(frozen=True)
class Location:
    root: Path
    relative: Path
    clients: tuple[str, ...]
    project: Path | None


def location(root: Path, home: Path) -> Location | None:
    """Classify only native skill directories. A custom label is not a scope."""
    if root == home / ".config/opencode/skills":
        return Location(root, Path(".config/opencode/skills"), (OPEN,), None)
    base = root.parent.parent
    relative = root.relative_to(base)
    clients = {
        Path(".agents/skills"): (OPEN, QODER),
        Path(".claude/skills"): (CLAUDE, OPEN),
        Path(".opencode/skills"): (OPEN,),
        Path(".qoder/skills"): (QODER,),
    }.get(relative)
    if not clients:
        return None
    return Location(root, relative, clients, None if base == home else base)


def overlap(a: Location, b: Location) -> tuple[str, ...]:
    if a.project and b.project and a.project != b.project:
        return ()
    return tuple(host for host in a.clients if host in b.clients)


def entry_names(client: str, declared: str, folder: str) -> set[str]:
    """Qoder and Claude may deduplicate by folder before reading the declared name."""
    keys = {declared.casefold()}
    if client in (CLAUDE, QODER):
        keys.add(folder.casefold())
    return keys
