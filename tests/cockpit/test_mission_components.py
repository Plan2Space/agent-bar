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


# ---------------------------------------------------------------- MC-01b
NOW = 1_000.0


def _view(**kw):
    base = dict(id="S1", name="Render Final", state=Activity.RUNNING, started=NOW - 1148)
    base.update(kw)
    return M.SessionView(**base)


def test_failed_step_with_empty_name_and_later_done_steps_use_the_failed_index():
    steps = [("a", M.StepState.DONE), ("", M.StepState.FAILED), ("c", M.StepState.DONE)]
    assert M.progress_model(steps).text.startswith("falha na etapa 2 de 3")


def test_chip_shows_name_and_time_and_never_cuts_the_time():
    m = M.session_chip_model(_view(name="Layout Customization Optimizer"), NOW)
    assert m.text == "Layout Customization Optimizer 19:08"                       # width is available: the name is NOT cut
    m = M.session_chip_model(_view(name="A very long session name that would never fit in any bar at all, really"), NOW)
    assert m.text.endswith("19:08") and "…" in m.text and len(m.text) <= 44        # only an extreme name is shortened, never the time
    assert M.session_chip_model(_view(name="Render"), NOW).text == "Render 19:08"


def test_chip_without_start_shows_no_clock_and_unknown_fields_are_absent():
    m = M.session_chip_model(_view(started=None), NOW)
    assert m.text == "Render Final —" and "tarefa" not in m.tooltip and "modelo" not in m.tooltip


def test_chip_tooltip_carries_task_model_stage_wait_heartbeat_and_demo_mark():
    m = M.session_chip_model(_view(task="renderizando câmera 5/8", model="claude-opus", stage="render",
                                   waiting_reason="gpu.lock", heartbeat_age_s=7, source="demonstração"), NOW)
    for part in ("tarefa: renderizando", "modelo: claude-opus", "etapa: render", "espera: gpu.lock",
                 "heartbeat há 7s", "DEMONSTRAÇÃO", "EXECUTANDO"):
        assert part in m.tooltip


def test_old_heartbeat_downgrades_an_active_session_to_stale():
    v = _view(heartbeat_age_s=300)
    assert M.effective_state(v) is Activity.STALE
    assert M.session_chip_model(v, NOW).role == "text_muted"
    assert M.effective_state(_view(heartbeat_age_s=5)) is Activity.RUNNING
    assert M.effective_state(_view(state=Activity.IDLE, heartbeat_age_s=999)) is Activity.IDLE
    assert M.effective_state(_view()) is Activity.RUNNING                  # no heartbeat info: nothing invented


def test_card_rows_only_list_known_fields_and_mark_the_source():
    rows = dict(M.card_rows(_view(goal="Render fotorrealista", agents=("SketchUp", "V-Ray GPU"),
                                  links=("o/r#1",), source="checkpoint"), NOW))
    assert rows["Objetivo"] == "Render fotorrealista" and rows["Agentes"] == "SketchUp, V-Ray GPU"
    assert rows["Tempo decorrido"] == "19:08" and rows["PRs/issues"] == "o/r#1" and rows["Origem"] == "checkpoint"
    assert "Modelo" not in rows and "Artefatos" not in rows and "Motivo da espera" not in rows


@pytest.mark.parametrize("phase,active", [(M.ExecPhase.OPEN, False), (M.ExecPhase.LOADED, False),
                                          (M.ExecPhase.EXECUTING, True)])
def test_only_an_executing_executor_counts_as_activity(phase, active):
    assert (M.executor_chip_model("V-Ray GPU", phase, 192).state is Activity.RUNNING) is active


def test_executor_chip_text_and_unknown_session():
    m = M.executor_chip_model("V-Ray GPU", M.ExecPhase.EXECUTING, 192)
    assert m.text == "V-Ray GPU 3:12" and "sessão: desconhecida" in m.tooltip
    assert "sessão: P2S-A" in M.executor_chip_model("SketchUp", M.ExecPhase.OPEN, None, "P2S-A").tooltip
    assert M.executor_chip_model("SketchUp", M.ExecPhase.OPEN, None).text == "SketchUp · processo aberto"[:17] + "…"


def test_agent_icon_state_words_and_monogram_fallback(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_BAR_ICONS", str(tmp_path))                # no logo here: draws the monogram
    ic = M.AgentIcon("Codex")
    ic.set_state(M.Connectivity.CONNECTED, Activity.RUNNING)
    assert "conectado" in ic.toolTip() and "executando" in ic.toolTip()
    ic.show()
    assert ic.ring.timer.isActive()
    ic.set_state(M.Connectivity.FAILED, Activity.IDLE)
    assert not ic.ring.timer.isActive() and "falhou" in ic.toolTip()
    ic.grab()


def test_logo_loader_rejects_path_tricks(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_BAR_ICONS", str(tmp_path))
    assert M.logo_pixmap("../x", 16) is None and M.logo_pixmap("", 16) is None


def test_session_chip_click_emits_the_id_and_card_expands(qapp):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    seen = []
    c = M.SessionChip(_view(), on_click=seen.append)
    c.show()
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert seen == ["S1"]
    card = M.SessionCard(_view(goal="x", progress=M.progress_model(current=5, total=8, unit="câmeras")))
    assert not card.body.isVisibleTo(card) and "Objetivo: x" in card.body.text()
    card.set_expanded(True)
    assert card.body.isVisibleTo(card) and card.toggle.text() == "▾"
    assert card.bar.model.fraction == pytest.approx(5 / 8) and card.bar.toolTip().startswith("62%")
    card.grab()


def test_card_progress_bar_is_indeterminate_without_a_measure_and_idle_when_not_active(qapp):
    card = M.SessionCard(_view())
    card.show()
    assert card.bar.model.fraction is None and card.bar.timer.isActive()
    card.update_view(_view(state=Activity.WAITING_RESOURCE), NOW)
    assert not card.bar.timer.isActive()


def test_hidden_parent_stops_child_animation_and_shows_it_again(qapp):
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    r = M.ActivityRing(20, parent)
    r.set_state(Activity.RUNNING)
    parent.show()
    assert r.timer.isActive()
    parent.hide()
    assert not r.timer.isActive()
    parent.show()
    assert r.timer.isActive()


def test_theme_change_repaints_live_widgets_and_drops_deleted_ones(qapp):
    from shiboken6 import delete
    a, b = M.ActivityRing(), M.ActivityRing()
    calls = []
    b.update = lambda *x: calls.append(1)                               # spy on the survivor
    delete(a)
    M._repaint_all(None)
    assert calls == [1] and a not in M._LIVE and b in M._LIVE


def test_session_card_text_is_readable_on_its_own_surface_in_every_theme(qapp, monkeypatch):
    """O card pinta a superfície com o tema; o texto tem de vir do mesmo tema (regressão: cinza claro do painel sobre rosa claro)."""
    import re
    from types import SimpleNamespace

    from PySide6.QtGui import QColor

    from agent_bar.cockpit.ui.theme import catalog as C

    def lum(c):
        f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
        return 0.2126 * f(c.redF()) + 0.7152 * f(c.greenF()) + 0.0722 * f(c.blueF())

    card = M.SessionCard(_view())
    bad = []
    for theme in C.THEMES:
        monkeypatch.setattr(M, "manager", lambda t=theme: SimpleNamespace(current=t, on_change=lambda *_: None))
        card.on_theme()
        m = re.search(r"rgb\((\d+),(\d+),(\d+)\)", card.styleSheet())
        text, surface = QColor(*map(int, m.groups())), QColor(theme.color("surface"))
        hi, lo = sorted((lum(text), lum(surface)), reverse=True)
        if (hi + 0.05) / (lo + 0.05) < 4.5:
            bad.append(theme.key)
    assert not bad, bad


def test_session_card_uses_session_words_letter_badge_and_progress_text(qapp):
    card = M.SessionCard(_view(letter="r", progress=M.progress_model(current=5, total=8, unit="câmeras")))
    assert card.status.text() == "EM EXECUÇÃO" and card.letter.text() == "R" and "Render Final" in card.title.text()
    assert card.ptext.text() == "62% (5/8 câmeras)"                           # texto só do que o modelo prova
    done = M.SessionCard(_view(state=Activity.IDLE, started=None))
    assert done.status.text() == "CONCLUÍDA"
    unk = M.SessionCard(_view(state=Activity.UNKNOWN, started=None))
    assert unk.status.text() == "DESCONHECIDO"                                # estado desconhecido não ganha palavra de sessão
    assert unk.ptext.text() == "sem medida" and unk.bar.model.fraction is None     # sem medida nem atividade: não diz "em andamento"
    assert not unk.bar.animating
    run = M.SessionCard(_view())
    assert run.ptext.text() == "em andamento" and run.bar.animating                # ativo sem medida: indeterminado


def test_session_card_letter_badge_text_is_readable_on_its_accent_in_every_theme(qapp, monkeypatch):
    import re
    from types import SimpleNamespace

    from PySide6.QtGui import QColor

    from agent_bar.cockpit.ui.theme import catalog as C

    card = M.SessionCard(_view())
    bad = []
    for theme in C.THEMES:
        monkeypatch.setattr(M, "manager", lambda t=theme: SimpleNamespace(current=t, on_change=lambda *_: None))
        card.on_theme()
        m = re.search(r"QLabel#letter \{ background: rgb\((\d+),(\d+),(\d+)\); color: rgb\((\d+),(\d+),(\d+)\)", card.styleSheet())
        v = list(map(int, m.groups()))
        hi, lo = sorted((M._luminance(QColor(*v[:3])), M._luminance(QColor(*v[3:]))), reverse=True)
        if (hi + 0.05) / (lo + 0.05) < 4.5:
            bad.append((theme.key, round((hi + 0.05) / (lo + 0.05), 2)))
    card.deleteLater()
    assert not bad, bad


# ---------------------------------------------------------------- floating window: always the dark palette (decision A)
def _ratio(a, b):
    la, lb = M._luminance(a), M._luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", __import__("agent_bar.cockpit.ui.theme.catalog", fromlist=["THEMES"]).THEMES,
                         ids=lambda t: t.key)
def test_exempt_window_widgets_use_the_dark_palette_in_every_theme_with_readable_contrast(theme):
    from PySide6.QtWidgets import QApplication, QWidget

    from agent_bar.cockpit.ui.theme import catalog
    from agent_bar.cockpit.ui.theme.qt import manager
    QApplication.instance() or QApplication([])
    mgr = manager()
    saved = mgr.current
    win, free = QWidget(), QWidget()
    win.setProperty("p2s_theme_exempt", True)
    child = QWidget(win)
    try:
        mgr.current = theme
        dark = catalog.get(catalog.DEFAULT)
        for role in ("bg", "surface", "surface_alt", "text", "text_muted", "success", "warning", "danger", "border"):
            assert M._c(child, role).name() == M.QColor(dark.color(role)).name(), role      # tema não vaza para a janela escura
        assert M._c(free, "surface").name() == M.QColor(theme.color("surface")).name()       # janela comum segue o tema
        for fg in ("text", "text_muted"):
            for bg in ("surface", "surface_alt", "bg"):
                assert _ratio(M._c(child, fg), M._c(child, bg)) >= 4.5, (fg, bg)
    finally:
        mgr.current = saved
        win.deleteLater()
        free.deleteLater()


def test_session_card_with_a_long_task_does_not_force_a_wide_minimum(qapp):
    card = M.SessionCard(_view(task="x " * 120), None)
    card.update_view(_view(task="x " * 120), NOW)
    assert card.minimumSizeHint().width() < 500


def test_stale_telemetry_progress_bar_is_dimmed_not_live_green(qapp):
    steps = M.progress_model([("a", M.StepState.DONE), ("b", M.StepState.DONE), ("c", M.StepState.PENDING)])
    live, old = (M.SessionCard(_view(progress=steps, heartbeat_age_s=age), None) for age in (1.0, 900.0))
    for card in (live, old):
        card.resize(400, 120)
        card.bar.resize(300, 8)
    assert old.bar.stale and not live.bar.stale
    px = lambda c: c.bar.grab().toImage().pixelColor(5, 4).name()                     # noqa: E731  (trecho preenchido)
    assert px(old) != px(live) and px(old) == M._c(old.bar, "text_muted").name()


def test_session_card_subline_has_agents_goal_and_model_and_the_task_on_its_own_line(qapp):
    card = M.SessionCard(_view(agents=("Claude", "Ollama"), goal="Otimizar layout", model="qwen3", task="testando variações"), None)
    assert card.sub.text() == "Claude + Ollama · Otimizar layout · modelo qwen3"
    assert card.task.text() == "testando variações" and not card.task.isHidden()
    bare = M.SessionCard(_view(), None)
    assert bare.sub.isHidden() and bare.task.isHidden()                                # sem dado declarado nao mostra nada
