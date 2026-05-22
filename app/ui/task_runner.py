from __future__ import annotations

from collections.abc import Callable
import inspect

from PySide6.QtCore import QObject, QThread, Signal


class TaskWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(object)

    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            try:
                signature = inspect.signature(self._fn)
                accepts_progress = len(signature.parameters) > 0
            except Exception:
                accepts_progress = False

            if accepts_progress:
                result = self._fn(self.progress.emit)
            else:
                result = self._fn()
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class _TaskCallbackProxy(QObject):
    success_signal = Signal(object)
    error_signal = Signal(str)
    progress_signal = Signal(object)

    def __init__(
        self,
        runner: "TaskRunner",
        thread: QThread,
        worker: TaskWorker,
        on_success: Callable[[object], None],
        on_error: Callable[[str], None],
        on_progress: Callable[[object], None] | None,
        on_finished: Callable[[], None] | None,
    ):
        super().__init__(runner)
        self._runner = runner
        self._thread = thread
        self._worker = worker
        self._on_success = on_success
        self._on_error = on_error
        self._on_progress = on_progress
        self._on_finished = on_finished
        self._cleaned = False

        self.success_signal.connect(self._handle_success)
        self.error_signal.connect(self._handle_error)
        self.progress_signal.connect(self._handle_progress)

    def _handle_success(self, result):
        try:
            self._on_success(result)
        finally:
            self._cleanup()

    def _handle_error(self, message: str):
        try:
            self._on_error(message)
        finally:
            self._cleanup()

    def _handle_progress(self, payload):
        if self._on_progress is not None:
            self._on_progress(payload)

    def _cleanup(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self._thread in self._runner._active_threads:
            self._runner._active_threads.remove(self._thread)
        if self in self._runner._active_proxies:
            self._runner._active_proxies.remove(self)
        self._thread.quit()
        self._thread.wait()
        self._worker.deleteLater()
        self._thread.deleteLater()
        if self._on_finished is not None:
            self._on_finished()
        self.deleteLater()


class TaskRunner(QObject):
    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._active_threads: list[QThread] = []
        self._active_proxies: list[_TaskCallbackProxy] = []

    def run(
        self,
        fn: Callable[[], object],
        on_success: Callable[[object], None],
        on_error: Callable[[str], None],
        on_progress: Callable[[object], None] | None = None,
        on_finished: Callable[[], None] | None = None,
    ) -> None:
        thread = QThread(self)
        worker = TaskWorker(fn)
        proxy = _TaskCallbackProxy(self, thread, worker, on_success, on_error, on_progress, on_finished)
        worker.moveToThread(thread)

        worker.finished.connect(proxy.success_signal.emit)
        worker.failed.connect(proxy.error_signal.emit)
        worker.progress.connect(proxy.progress_signal.emit)
        thread.started.connect(worker.run)

        self._active_threads.append(thread)
        self._active_proxies.append(proxy)
        thread.start()
