"""Only the selected, opted-in project can run a background history pass."""

import threading

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot

from skill_manager.library.codex_history import Reader, collect
from skill_manager.library.learning import Learning, destinations, routable, sources, suggestions
from skill_manager.library.manager import Library
from skill_manager.library.packages import LibraryError
from skill_manager.library.paths import long_path
from skill_manager.library.projects import project_key
from skill_manager.library.review_queue import background_review

from .codex import find_codex


class Signals(QObject):
    done = Signal(str, str)
    progress = Signal(str, str)


class Pass(QRunnable):
    def __init__(self, store, automatic, cancel, observed, routes=None):
        super().__init__()
        self.done = Signals()
        self.store = store
        self.automatic = automatic
        self.cancel = cancel
        self.observed = observed
        self.routes = routes or {}
        self.previous = store.settings()
        self.pending = None
        self.reviewing = False

    def announce_review(self):
        self.reviewing = True
        self.done.progress.emit(self.store.scope, "正在检查空闲状态并准备 Codex 复盘…")

    def run(self):
        store = self.store
        try:
            previous = self.previous
            if (
                self.cancel.is_set()
                or (self.automatic and not previous["automatic"])
                or previous["generation"] != store.settings()["generation"]
            ):
                raise LibraryError("已暂停")
            binary = find_codex()
            if not binary:
                raise LibraryError("未找到 Codex，已保留现有记录")
            lib = Library(store.path.parent)
            rows = lib.inventory()
            known = sources(rows, lib.roots)
            # Only include project sources observed in the current host list.
            known.update(self.observed)
            with Reader(binary, self.cancel) as client:
                message = collect(
                    client, store, known, previous, self.cancel, automatic=self.automatic
                )
            if not self.cancel.is_set():
                tasks = store.tasks()
                targets = destinations(rows, lib.roots)
                pending = suggestions(
                    tasks,
                    known,
                    store.refresh_history(lib.history()),
                    rows,
                    targets,
                    self.routes,
                )
                self.pending = len(pending)
                if self.automatic and store.settings()["generation"] == previous["generation"] + 1:
                    try:
                        note = background_review(
                            store,
                            binary,
                            self.cancel,
                            pending,
                            tasks,
                            known,
                            targets,
                            self.announce_review,
                        )
                    except LibraryError as exc:
                        note = "复盘暂停 · " + str(exc)
                    except Exception:
                        note = "复盘未完成，已保留本地建议"
                    if note:
                        message += " · " + note
        except LibraryError as exc:
            message = str(exc)
        except Exception:
            message = "历史读取未完成，请检查本机 Codex 版本、项目目录和权限。"
        if self.cancel.is_set():
            message = "已取消复盘" if self.reviewing else "已取消读取"
        self.done.done.emit(store.scope, message)


class Learner(QObject):
    changed = Signal(str, str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.job = None
        self.reviewing = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.background)
        self.timer.start(10 * 60 * 1000)

    def background(self):
        w = self.window
        if (
            self.job
            or self.reviewing
            or w.pending_check
            or not w.project
            or not long_path(w.project).is_dir()
            or not long_path(w.lib.folder / "learning.db").is_file()
        ):
            return
        try:
            store = Learning(w.lib.folder, w.project)
            if store.settings()["automatic"]:
                self.start(store, True)
        except Exception:
            return  # a background check never raises a modal error

    def start(self, store, automatic=False):
        if (
            self.job
            or self.reviewing
            or store.project != self.window.project
            or not long_path(store.project).is_dir()
        ):
            return
        observed = sources([r for r in self.window.rows if r.observed], self.window.lib.roots)
        job = Pass(
            store,
            automatic,
            threading.Event(),
            observed,
            routable(self.window.snapshot, store.project),
        )
        job.done.done.connect(self.finished, Qt.ConnectionType.QueuedConnection)
        job.done.progress.connect(self.changed, Qt.ConnectionType.QueuedConnection)
        self.job = job
        self.changed.emit(store.scope, "正在读取已结束的 Codex 任务…")
        QThreadPool.globalInstance().start(job, -1)

    @Slot(str, str)
    def finished(self, scope, message):
        self.badge(scope, self.job.pending)
        self.job = None
        self.changed.emit(scope, message)

    def badge(self, scope, count):
        if count is not None and self.window.project and scope == project_key(self.window.project):
            self.window.tabs["能力进化"][0].setText("  能力进化" + (f"   {count}" if count else ""))

    def stop(self):
        self.window.tabs["能力进化"][0].setText("  能力进化")
        if self.job:
            self.job.cancel.set()
