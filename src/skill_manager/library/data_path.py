"""Keep the application's merged AppData view while opening the exact learning file."""

import os
from pathlib import Path

from .packages import LibraryError, linked
from .paths import long_path


def _package_location() -> tuple[Path, str] | None:
    """Derive both pieces of the Windows mapping from the current process, never the file."""
    if os.name != "nt":
        return None

    import ctypes

    try:
        family = ctypes.create_unicode_buffer(256)
        length = ctypes.c_uint(len(family))
        if ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(length), family):
            return None
        local = ctypes.create_unicode_buffer(260)
        # CSIDL_LOCAL_APPDATA | CSIDL_FLAG_DONT_VERIFY. Do not create anything.
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x001C | 0x4000, None, 0, local):
            return None
    except (AttributeError, OSError):
        return None
    if not family.value or not Path(local.value).is_absolute():
        return None
    return Path(local.value), family.value


def _same_package_file(logical: Path, physical: Path) -> bool:
    mapping = _package_location()
    if not mapping:
        return False
    local, family = mapping
    relative = Path("Skill Manager", "library", "learning.db")
    expected = local / "Packages" / family / "LocalCache" / "Local" / relative
    if logical != local / relative or physical != expected:
        return False
    # Plain AppData and LocalCache may contain different subsets of this library.
    # Never switch the library folder, follow a junction or select another database.
    for path in (logical, physical):
        while path != local:
            if linked(path):
                return False
            path = path.parent
    return (
        not linked(local)
        and physical.resolve(strict=True) == physical
        and long_path(physical).is_file()
        and long_path(logical).samefile(long_path(physical))
    )


def learning_database(path: Path) -> Path:
    """Only accept a redirected learning.db if it is the same file in our MSIX overlay."""
    if not linked(path):
        logical, physical = path.absolute(), path.resolve()
        if physical == logical:
            return path
        if _same_package_file(logical, physical):
            return physical
    raise LibraryError("学习库路径已被重定向，请检查数据目录")
