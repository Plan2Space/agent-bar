"""Reprodução determinística do flake do #321: espera de prazo fixo × `settle`, que observa o trabalho.

Sob carga, o relógio anda e a thread não. Aqui isso é simulado sem carga de verdade: um `time.monotonic` que salta 5 s a
cada leitura, e um trabalho em thread que só termina quando o teste o libera. A espera antiga (cópia literal da de
test_run_vision.py) desiste com o trabalho ainda em curso; `settle` espera o trabalho e passa.
"""
from __future__ import annotations

import itertools
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from tests.cockpit.qt_wait import FutureTracker, settle  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def old_wait(cond, timeout=20.0):                                            # a espera de test_run_vision.py até aqui
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        _APP.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def starved_clock(monkeypatch):
    """Cada leitura do relógio avança 5 s: a máquina "parou" para a thread, o prazo de parede não."""
    ticks = itertools.count()
    base = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: base + 5.0 * next(ticks))


def _slow_job(pool, tracker, release):
    result: dict = {}

    def job():
        release.wait(10)
        result["gallery"] = ["render"]
    tracker.wrap(pool.submit)(job)
    return result


def test_a_fixed_deadline_gives_up_while_the_work_is_still_running(starved_clock):
    """O sintoma: ERROR no setup com o trabalho ainda em curso (o flake, reproduzido sempre)."""
    pool, tracker, release = ThreadPoolExecutor(1), FutureTracker(), threading.Event()
    result = _slow_job(pool, tracker, release)
    assert old_wait(lambda: "gallery" in result) is False
    assert tracker.pending()                                                 # desistiu antes de o trabalho acabar
    release.set()
    pool.shutdown(wait=True)


def test_settle_waits_for_the_work_not_the_clock(starved_clock):
    pool, tracker, release = ThreadPoolExecutor(1), FutureTracker(), threading.Event()
    result = _slow_job(pool, tracker, release)
    threading.Timer(0.3, release.set).start()                                # o trabalho acaba "tarde"
    assert settle(_APP, lambda: "gallery" in result, tracker.pending) is True
    pool.shutdown(wait=True)


def test_settle_fails_fast_when_the_work_ended_without_the_condition():
    """Bug de verdade não espera o teto: o trabalho acabou e a condição não veio → False em ~drain."""
    pool, tracker = ThreadPoolExecutor(1), FutureTracker()
    tracker.wrap(pool.submit)(lambda: None)
    start = time.perf_counter()
    assert settle(_APP, lambda: False, tracker.pending, ceiling=60, drain=0.2) is False
    assert time.perf_counter() - start < 5
    pool.shutdown(wait=True)


def test_settle_gives_up_at_the_ceiling_when_the_work_hangs():
    release = threading.Event()
    pool, tracker = ThreadPoolExecutor(1), FutureTracker()
    tracker.wrap(pool.submit)(lambda: release.wait(10))
    assert settle(_APP, lambda: False, tracker.pending, ceiling=0.3) is False
    release.set()
    pool.shutdown(wait=True)
