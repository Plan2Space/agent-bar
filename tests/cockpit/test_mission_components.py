"""MC-01a (MISSION-CONTROL-002 §3): models without a screen + one check per declared widget state."""

import pytest

from agent_bar.activity import Activity
from agent_bar.cockpit.ui import mission as M


# ---------------------------------------------------------------- models (no Qt needed)
@pytest.mark.parametrize("state", list(Activity))
def test_every_activity_has_a_word_and_a_theme_role(state):
    word, role = M.status_model(state)
    assert word and word == word.upper()
    from agent_bar.cockpit.ui.theme.tokens import COLOR_ROLES
    assert role in COLOR_ROLES


def test_ring_spins_only_for_proven_execution():
    assert M.ring_mode(Activity.RUNNING) is M.RingMode.SPINNING
    assert M.ring_mode(Activity.BACKGROUND_RUNNING) is M.RingMode.SPINNING
    assert M.ring_mode(Activity.WAITING_RESOURCE) is M.RingMode.WAITING
    assert M.ring_mode(Activity.STALE) is M.RingMode.STALE
    assert M.ring_mode(Activity.UNKNOWN) is M.RingMode.STALE
    assert M.ring_mode(Activity.IDLE) is M.RingMode.STOPPED


def test_meter_with_limit_shows_value_limit_and_percent():
    m = M.meter_model(9.4, 16, "GB")
    assert m.text == "9,4 / 16 GB (59%)" and m.fraction == pytest.approx(9.4 / 16) and m.role == "success"


def test_meter_percent_thresholds():
    assert M.meter_model(28).role == "success"
    assert M.meter_model(80).role == "warning"
    assert M.meter_model(95).role == "danger"
    assert M.meter_model(140).fraction == 1.0


def test_meter_absent_is_unknown_and_old_is_stale():
    assert M.meter_model(None).text == "desconhecido" and M.meter_model(None).fraction is None
    stale = M.meter_model(50, age_s=12)
    assert stale.fraction is None and "vencida" in stale.text and "12s" in stale.text


def test_meter_without_limit_in_non_percent_unit_has_no_fraction():
    m = M.meter_model(71, unit="°C")
    assert m.fraction is None and m.text == "71 °C"


def test_progress_needs_a_unit_to_show_percent():
    assert M.progress_model(current=5, total=8, unit="câmeras").text == "62% (5/8 câmeras)"
    assert M.progress_model(current=5, total=8).fraction is None          # no unit: never a percentage
    assert M.progress_model().text == "em andamento"


def test_progress_from_declared_steps():
    steps = [("interpretar", M.StepState.DONE), ("preferências", M.StepState.DONE),
             ("catálogo", M.StepState.CURRENT), ("restrições", M.StepState.PENDING)]
    p = M.progress_model(steps)
    assert p.fraction == 0.5 and p.text == "etapa 3 de 4: catálogo"


def test_lock_states():
    assert M.lock_text("gpu.lock", None, None) == ("gpu.lock: livre", "success")
    assert M.lock_text("gpu.lock", "P2S-A", 125) == ("gpu.lock: ocupado por P2S-A há 2:05", "warning")
    assert M.lock_text("gpu.lock", "P2S-A", 125, stale=True)[1] == "text_muted"


# ---------------------------------------------------------------- widgets
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_ring_timer_runs_only_while_spinning(qapp):
    r = M.ActivityRing()
    r.show()
    r.set_state(Activity.RUNNING)
    assert r.timer.isActive()
    r.set_state(Activity.WAITING_DEPENDENCY)
    assert not r.timer.isActive() and r.mode is M.RingMode.WAITING
    r.grab()                                                            # paints without error in every mode
    r.set_state(Activity.STALE)
    r.grab()


def test_status_and_lock_indicators_render_their_words(qapp):
    s = M.StatusIndicator(Activity.RUNNING)
    assert s.text() == "EXECUTANDO"
    s.set_state(Activity.FAILED)
    assert s.text() == "FALHOU"
    s.grab()
    lk = M.LockIndicator("sketchup.lock")
    assert lk.text() == "sketchup.lock: livre"
    lk.set_lock("P2S-B", 30)
    assert "ocupado por P2S-B" in lk.text()
    assert lk.width() > s.width()
    lk.grab()


def test_meter_and_progress_widgets(qapp):
    m = M.ResourceMeter("VRAM")
    m.set_value(9.4, 16, "GB")
    assert "59%" in m.toolTip()
    m.grab()
    w = M.WorkflowProgress()
    w.show()
    w.set_progress()
    assert w.timer.isActive() and w.model.fraction is None           # indeterminate animates
    w.set_progress(current=1, total=4, unit="etapas")
    assert not w.timer.isActive() and w.model.fraction == 0.25
    w.set_progress(active=False)
    assert not w.timer.isActive()                                    # nothing running: no animation
    w.grab()


def test_widgets_repaint_on_theme_change_without_holding_them(qapp):
    import gc
    gc.collect()
    before = len(M._LIVE)
    r = M.ActivityRing()
    assert r in M._LIVE and len(M._LIVE) == before + 1
    r.deleteLater()
    del r
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    assert len(M._LIVE) == before                                    # the theme hook does not keep widgets alive


# ---------------------------------------------------------------- review fixes (PR #262)
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_telemetry_is_unknown_not_a_crash(bad):
    assert M.meter_model(bad).text == "desconhecido"
    assert M.meter_model(5, bad, "GB").text == "desconhecido"
    assert M.progress_model(current=bad, total=8, unit="x").fraction is None
    assert M.progress_model(current=1, total=bad, unit="x").fraction is None


def test_invalid_limit_is_treated_as_no_limit():
    assert M.meter_model(5, -4, "GB").fraction is None and M.meter_model(5, 0, "GB").text == "5 GB"
    assert M.progress_model(current=1, total=-2, unit="x").fraction is None
    assert M.progress_model(current=0, total=0, unit="x").text == "em andamento"


def test_progress_text_for_finished_and_failed_steps_is_in_words():
    done = [("a", M.StepState.DONE), ("b", M.StepState.DONE)]
    assert M.progress_model(done).text == "2 de 2 etapas concluídas"
    failed = [("a", M.StepState.DONE), ("b", M.StepState.FAILED), ("c", M.StepState.PENDING)]
    p = M.progress_model(failed)
    assert p.text == "falha na etapa 2 de 3: b" and p.fraction == pytest.approx(1 / 3)


def test_animation_timers_stop_when_hidden_and_resume_when_shown(qapp):
    r = M.ActivityRing()
    r.set_state(Activity.RUNNING)
    assert not r.timer.isActive()                                      # never shown: no animation
    r.show()
    assert r.timer.isActive()
    r.hide()
    assert not r.timer.isActive()
    r.show()
    assert r.timer.isActive()
    w = M.WorkflowProgress()
    w.set_progress()
    assert not w.timer.isActive()
    w.show()
    assert w.timer.isActive()
    w.hide()
    assert not w.timer.isActive()


def test_theme_hook_survives_a_deleted_widget_and_a_new_manager(qapp):
    from agent_bar.cockpit.ui.theme import qt as Q
    a, b = M.ActivityRing(), M.ActivityRing()
    from shiboken6 import delete
    delete(a)
    M._repaint_all(None)                                               # must not raise; b still repaints
    assert b in M._LIVE
    old = Q._MANAGER
    try:
        Q._MANAGER = Q.ThemeManager(load_key=lambda: "plan2space", save_key=lambda _k: None)
        M.ActivityRing()
        assert any(m is Q._MANAGER for m in M._HOOKED_ON)
    finally:
        Q._MANAGER = old
