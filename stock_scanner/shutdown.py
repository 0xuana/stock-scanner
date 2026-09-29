"""Signal handling for bounded, user-controlled scanner shutdown."""

from __future__ import annotations

import logging
import os
import signal
from collections.abc import Callable
from threading import Timer
from types import FrameType

LOG = logging.getLogger(__name__)


class InterruptController:
    """Turn the first SIGINT into cancellation and the second into immediate exit."""

    def __init__(
        self,
        *,
        grace_seconds: float = 3.0,
        force_exit: Callable[[int], object] = os._exit,
        timer_factory: Callable[[float, Callable[[], object]], Timer] = Timer,
    ) -> None:
        self.grace_seconds = grace_seconds
        self.force_exit = force_exit
        self.timer_factory = timer_factory
        self.requested = False
        self._timer: Timer | None = None

    def install(self) -> None:
        signal.signal(signal.SIGINT, self.handle)

    def handle(self, signum: int, frame: FrameType | None) -> None:
        del signum, frame
        if self.requested:
            LOG.warning("second interrupt received; forcing immediate exit")
            self.force_exit(130)
            return

        self.requested = True
        LOG.warning(
            "interrupt received; cancelling queued work (press Ctrl+C again to force)"
        )
        self._timer = self.timer_factory(
            self.grace_seconds, lambda: self.force_exit(130)
        )
        self._timer.daemon = True
        self._timer.start()
        raise KeyboardInterrupt
