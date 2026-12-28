"""Run team I/O off the GUI thread, delivering only to a live panel."""

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot


class _Events(QObject):
    complete = Signal(object, object)


class _Work(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.events = _Events()

    def run(self):
        try:
            value = self.fn()
        except Exception as exc:
            self.events.complete.emit(None, exc)
        else:
            self.events.complete.emit(value, None)


class _Delivery(QObject):
    def __init__(self, parent, done, failed):
        super().__init__(parent)
        self.done = done
        self.failed = failed

    @Slot(object, object)
    def deliver(self, value, exc):
        self.deleteLater()
        if exc is not None:
            self.failed(exc)
        else:
            self.done(value)


def run(parent, fn, done, failed):
    work = _Work(fn)
    delivery = _Delivery(parent, done, failed)
    work.events.complete.connect(delivery.deliver, Qt.ConnectionType.QueuedConnection)
    QThreadPool.globalInstance().start(work)
