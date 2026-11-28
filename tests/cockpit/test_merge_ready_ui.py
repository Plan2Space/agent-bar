"""F4 na tela: "Claude, mergeia os prontos" em Notificações → Precisa de você. A leitura e a execução rodam fora do
thread da GUI; a confirmação mostra a lista exata e o padrão do diálogo é Cancelar; só a lista confirmada é executada."""
from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_bar import merge_ready as MR  # noqa: E402

_APP = QApplication.instance() or QApplication([])
SHA = "a" * 40


def cand(n, ready=True, risk="LOW"):
    return MR.Candidate("o/r", n, SHA, risk, "success", ready, 0, reasons=[] if ready else ["CI não está verde (failure)"])


def wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        _APP.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def panel():
    from agent_bar.cockpit.notifications import NotificationCenter
    from agent_bar.cockpit.ui.notifications_area import NeedsYouPanel
    center = NotificationCenter(":memory:")
    p = NeedsYouPanel(center)
    yield p
    p.shutdown_merge()
    p.deleteLater()
    center.close()


def test_without_a_merge_flow_the_button_is_not_offered(panel):
    assert not panel.merge_btn.isVisible() or not panel.merge_btn.isEnabled()


def test_cancel_runs_nothing_and_confirm_runs_only_the_ready_list(panel):
    asked, ran = [], []
    cands = [cand(1), cand(2, ready=False), cand(3, risk="HIGH")]
    panel.set_merge_flow(assess=lambda: cands,
                         execute=lambda confirmed: ran.append([c.number for c in confirmed]) or
                         [MR.Outcome("o/r", c.number, c.risk != "HIGH", "ok") for c in confirmed],
                         confirm=lambda text: asked.append(text) or False)
    panel.merge_btn.click()
    assert wait(lambda: bool(asked))
    assert "o/r#1" in asked[0] and "Ficam de fora" in asked[0] and MR.HIGH_NOTE in asked[0]
    assert wait(lambda: panel.merge_btn.isEnabled()) and ran == []                 # Cancelar (o padrão): nada roda
    panel._confirm = lambda text: asked.append(text) or True
    panel.merge_btn.click()
    assert wait(lambda: bool(ran))
    assert ran == [[1, 3]]                                                         # só os prontos da lista
    assert wait(lambda: "mergeado" in panel.merge_status.text() or "1 mergeado" in panel.merge_status.text())


def test_nothing_ready_says_so_and_never_asks(panel):
    asked = []
    panel.set_merge_flow(assess=lambda: [cand(2, ready=False)], execute=lambda c: [],
                         confirm=lambda text: asked.append(text) or True)
    panel.merge_btn.click()
    assert wait(lambda: "nenhum pr pronto" in panel.merge_status.text().lower())
    assert asked == []


def test_the_reading_and_the_execution_run_off_the_gui_thread(panel):
    import threading
    where = []

    def assess():
        where.append(threading.current_thread() is threading.main_thread())
        return [cand(1)]

    def execute(confirmed):
        where.append(threading.current_thread() is threading.main_thread())
        return [MR.Outcome("o/r", 1, True, "mergeado")]
    panel.set_merge_flow(assess=assess, execute=execute, confirm=lambda text: True)
    panel.merge_btn.click()
    assert wait(lambda: len(where) == 2) and where == [False, False]
