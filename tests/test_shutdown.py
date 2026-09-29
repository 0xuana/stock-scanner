from __future__ import annotations

import signal

import pytest

from stock_scanner.shutdown import InterruptController


class FakeTimer:
    def __init__(self, delay: float, callback) -> None:
        self.delay = delay
        self.callback = callback
        self.daemon = False
        self.started = False

    def start(self) -> None:
        self.started = True


def test_first_interrupt_starts_forced_exit_deadline() -> None:
    timers: list[FakeTimer] = []
    exit_codes: list[int] = []
    controller = InterruptController(
        grace_seconds=3,
        force_exit=exit_codes.append,
        timer_factory=lambda delay, callback: timers.append(
            FakeTimer(delay, callback)
        )
        or timers[-1],
    )

    with pytest.raises(KeyboardInterrupt):
        controller.handle(signal.SIGINT, None)

    assert controller.requested
    assert len(timers) == 1
    assert timers[0].delay == 3
    assert timers[0].daemon
    assert timers[0].started
    assert exit_codes == []


def test_second_interrupt_forces_immediate_exit() -> None:
    exit_codes: list[int] = []
    controller = InterruptController(
        force_exit=exit_codes.append,
        timer_factory=FakeTimer,
    )

    with pytest.raises(KeyboardInterrupt):
        controller.handle(signal.SIGINT, None)
    controller.handle(signal.SIGINT, None)

    assert exit_codes == [130]
