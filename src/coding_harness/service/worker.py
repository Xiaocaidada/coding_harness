"""Background thread wrapper for one session execution."""

from __future__ import annotations

import threading
from collections.abc import Callable

from coding_harness.runtime.loop import BaselineResult

DoneCallback = Callable[["SessionWorker"], None]


class SessionWorker:
    """Runs a synchronous session runner off the caller's thread."""

    def __init__(
        self,
        runner: Callable[[], BaselineResult],
        on_done: DoneCallback,
    ) -> None:
        self._runner = runner
        self._on_done = on_done
        self.result: BaselineResult | None = None
        self.error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="coding-harness-session",
            daemon=True,
        )

    @property
    def thread(self) -> threading.Thread:
        return self._thread

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            self.result = self._runner()
        except BaseException as exc:  # noqa: BLE001 - surfaced through the service
            self.error = exc
        finally:
            self._on_done(self)