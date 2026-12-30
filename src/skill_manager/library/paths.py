"""Use the extended Win32 namespace for I/O below a trusted absolute directory."""

from __future__ import annotations

import os
from pathlib import Path


def clean_path(value: str) -> Path:
    """Use one logical Windows spelling for path comparisons and durable IDs."""
    if value.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + value[8:])
    return Path(value.removeprefix("\\\\?\\"))


def io_path(path: Path) -> Path:
    """Prefix only absolute, normalized paths. Keep identities and saved paths unchanged.

    A short directory may contain a long package, generated digest or recovery
    filename. Choose the namespace before walking or creating its children.
    Never add a verbatim prefix to a path containing traversal components.
    """
    if os.name != "nt" or not path.is_absolute() or ".." in path.parts:
        return path
    value = str(path)
    if value.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    if value.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + value[2:])
    return Path("\\\\?\\" + value)


def long_path(path: Path) -> Path:
    """Use the extended name for an individual entry approaching Win32's limit."""
    if os.name == "nt" and len(str(path).encode("utf-16-le", "surrogatepass")) >= 2 * 248:
        return io_path(path)
    return path


def children(path: Path):
    """Enumerate through the physical name and retain logical paths for consumers."""
    for entry in io_path(path).iterdir():
        yield path / entry.name
