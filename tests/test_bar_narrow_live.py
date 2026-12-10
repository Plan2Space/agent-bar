"""Barra em monitor estreito com conteúdo vivo (MC-R21): sessão em execução, executor vivo e progresso de render
aparecem antes de agente ocioso e do texto da marca. Dados do cenário de demonstração (sintéticos)."""
from __future__ import annotations

import datetime as dt

import pytest

from agent_bar import demo_scenarios as demo
from agent_bar import geometry as geo
from agent_bar import window as W
from agent_bar.activity import Activity
from agent_bar.bar_widgets import featured_workflow
from agent_bar.cockpit.ui.mission import SessionView, progress_model
from tests.test_agent_bar import gui  # noqa: F401


def _narrow(bar, app, monkeypatch, width: int, tmp_path) -> None:
    bar.on_snapshot(demo.build("E", tmp_path))
    bar.show()
    app.processEvents()
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, width, 1536)])
    bar.settings.bar_w = 0
    bar._reclamp()
    app.processEvents()


def _live_visible(bar) -> tuple[bool, bool, bool]:
    return (any(c.isVisibleTo(bar) for c in bar.session_chips.values()),
            bar.engine_chips["vray"].isVisibleTo(bar),
            bar.workflow.isVisibleTo(bar))


def test_on_the_narrow_vertical_monitor_what_is_alive_stays(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 864, tmp_path)                                   # 824 px úteis
    assert bar.width() <= 864 - W.SCREEN_MARGIN, (bar.width(), bar.layout().sizeHint().width())
    assert _live_visible(bar) == (True, True, True)
    assert bar.workflow.text() == "Render 5/8"
    assert not bar.brand.name.isVisibleTo(bar)                                      # o texto da marca cede antes
    assert not bar.sublabels["GitHub"].isVisibleTo(bar)                             # e o "ocioso" também
    assert bar.icons["GitHub"].isVisibleTo(bar) and bar.cockpit_btn.isVisibleTo(bar)


def test_on_a_wide_monitor_nothing_is_cut(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    assert bar._shed == set() and bar._compact == set()
    assert _live_visible(bar) == (True, True, True)
    assert bar.brand.name.isVisibleTo(bar) and bar.sublabels["GitHub"].isVisibleTo(bar)
    assert bar.resources.isVisibleTo(bar)


@pytest.mark.parametrize("width", [480, 560, 640, 720, 800, 864, 960, 1100, 1300, 1600])
def test_at_any_width_nothing_idle_is_shown_while_something_alive_is_cut(gui, monkeypatch, tmp_path, width):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, width, tmp_path)
    if not all(_live_visible(bar)):
        assert not bar.brand.name.isVisibleTo(bar)
        assert not bar.sublabels["GitHub"].isVisibleTo(bar)
        assert not bar.pr.isVisibleTo(bar)


def test_nothing_overlaps_on_the_narrow_monitor(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 864, tmp_path)
    lay = bar.layout()
    boxes = [lay.itemAt(i).geometry() for i in range(lay.count())
             if lay.itemAt(i).widget() is None or lay.itemAt(i).widget().isVisibleTo(bar)]
    boxes = sorted((b for b in boxes if b.width() > 0), key=lambda b: b.x())
    assert all(a.x() + a.width() <= b.x() for a, b in zip(boxes, boxes[1:]))
    assert boxes[-1].x() + boxes[-1].width() <= bar.width()


def _session(**kw) -> SessionView:
    base = dict(id="s1", name="Layout", state=Activity.RUNNING, stage="testando variações", heartbeat_age_s=1.0,
                progress=progress_model(current=4, total=6, unit="variações"))
    base.update(kw)
    return SessionView(**base)


def test_without_a_live_render_the_running_session_with_measured_progress_is_featured():
    f = featured_workflow(None, [_session()], dt.datetime.now(dt.timezone.utc))
    assert (f.title, f.step) == ("Layout 67%", "testando variações")
    assert f.fraction == pytest.approx(4 / 6) and "4/6 variações" in f.tooltip


@pytest.mark.parametrize("change", [{"progress": None}, {"progress": progress_model()}, {"heartbeat_age_s": 900.0},
                                    {"state": Activity.WAITING_RESOURCE}],
                         ids=["no-progress", "indeterminate", "stale-heartbeat", "waiting"])
def test_nothing_is_featured_without_a_running_session_with_measured_progress(change):
    assert featured_workflow(None, [_session(**change)], dt.datetime.now(dt.timezone.utc)) is None


def test_a_long_step_is_shortened_on_the_bar_and_whole_in_the_tooltip():
    long = "otimizando o layout da suíte com guarda-roupa variando faces, posição e profundidade"
    f = featured_workflow(None, [_session(stage=long)], dt.datetime.now(dt.timezone.utc))
    assert len(f.step) <= 30 and f.step.endswith("…") and long in f.tooltip
