"""MC-07: cenários de DEMONSTRAÇÃO A–F — sempre marcados, nunca execução real, e cada um mostra o que a SPEC (§5) pede."""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_bar import demo_scenarios as D
from agent_bar.activity import Activity
from agent_bar.queues import panel_rows, strip_parts
from agent_bar.session_heartbeats import merge_views
from agent_bar.session_views import bar_sessions
from agent_bar.trace_view import live_vray_mode, render_progress

NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)


def _views(s):
    return {v.name: v for v in merge_views([], s.heartbeats, NOW)}


@pytest.mark.parametrize("key", sorted(D.SCENARIOS))
def test_every_scenario_is_marked_demonstration_and_never_real(key, tmp_path):
    s = D.build(key, tmp_path, NOW, 100.0)
    assert s.observation.source == "demonstração" and "DEMONSTRAÇÃO" in s.observation.reason
    assert s.p2s.root.startswith("DEMONSTRAÇÃO")
    assert all(r["goal"] == "DEMONSTRAÇÃO" for r in s.heartbeats.values())
    assert all(sid.startswith(f"demo-{key.lower()}-") for sid in s.heartbeats)
    assert s.queues is None or s.queues.store == "demonstração"
    assert "DEMONSTRAÇÃO" in (s.gpu.name if s.gpu else "DEMONSTRAÇÃO")


def test_a_is_idle(tmp_path):
    s = D.build("A", tmp_path, NOW, 100.0)
    assert not s.heartbeats and all(a.state is Activity.IDLE for a in s.activity.values())
    assert bar_sessions(s.p2s, NOW, s.heartbeats) == ([], 0)


def test_b_parallel_engineering_with_a_local_review_and_tests(tmp_path):
    s = D.build("B", tmp_path, NOW, 100.0)
    v = _views(s)
    assert {"API", "UI", "Revisão", "Testes"} <= set(v)
    assert v["Revisão"].agents == ("ollama",) and v["Revisão"].state is Activity.BACKGROUND_RUNNING
    assert v["Testes"].progress is not None                                    # unidade declarada: testes
    assert s.activity["Claude"].running == 3 and [e.kind for e in s.engines] == ["tests"]


def test_c_resource_wait_shows_reason_time_and_the_busy_lock(tmp_path):
    s = D.build("C", tmp_path, NOW, 100.0)
    waiting = [v for v in _views(s).values() if v.state is Activity.WAITING_RESOURCE]
    assert len(waiting) == 2 and all(v.waiting_reason for v in waiting)
    assert s.p2s.locks[0].name == "sketchup.lock" and [e.kind for e in s.engines] == ["sketchup"]
    assert ("Espera 1", "vray_gpu", "demo-c-wait1 · SKETCHUP_BUSY · há 7 min") in panel_rows(s.queues)


def test_d_layout_customization_is_a_declared_demonstration_workflow(tmp_path):
    s = D.build("D", tmp_path, NOW, 100.0)
    v = _views(s)["Layout Customization"]
    assert "DEMONSTRAÇÃO" in v.task and v.progress is not None and set(v.agents) == {"claude", "ollama"}
    assert _views(s)["Quality Harness"].state is Activity.WAITING_DEPENDENCY


def test_e_render_progress_comes_from_the_real_span_reader(tmp_path):
    now = dt.datetime.now(dt.timezone.utc)                                      # spans vivos: frescos de verdade
    s = D.build("E", tmp_path, now, 100.0)
    run = s.runs.runs[0]
    assert (tmp_path / "demo-e-run" / "spans.jsonl").is_file() and len(run.spans) == 7
    assert render_progress(s.runs, now) == "Render 5/8" and live_vray_mode(s.runs, now) == "gpu"


def test_f_failures_and_recovery(tmp_path):
    s = D.build("F", tmp_path, NOW, 100.0)
    v = _views(s)
    assert v["Rate limit"].state is Activity.RATE_LIMITED and v["Sem recurso"].state is Activity.FAILED
    assert v["Heartbeat perdido"].heartbeat_age_s == 900.0                      # o card rebaixa para vencido
    assert v["Recuperada"].state is Activity.RUNNING and s.activity["Ollama"].state is Activity.STALE
    assert s.gpu.age_s(100.0) == 60.0                                           # telemetria vencida (> 6 s)
    parts, tips = strip_parts(s.queues)
    assert "DLQ 2" in parts and "GPU fila —" in parts and "indisponível" in tips[-1]


@pytest.mark.parametrize("key", sorted(D.SCENARIOS))
def test_bar_and_panel_render_each_scenario_with_the_demonstration_title(key, tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from agent_bar import geometry as geo
    from agent_bar import settings as cfg
    from agent_bar import window as w
    from agent_bar.core import AppCore
    app = QApplication.instance() or QApplication([])
    saved = w.screen_bounds
    w.screen_bounds = lambda: [geo.Rect(0, 0, 4000, 1200)]
    try:
        settings = cfg.Settings()
        bar = w.Bar(settings, core=AppCore(settings, tray_available=lambda: False))
        bar.worker.snapshot.disconnect(bar.on_snapshot)
        bar.worker.stop()
        bar.on_snapshot(D.build(key, tmp_path))
        bar.details.show()
        app.processEvents()
        assert "DEMONSTRAÇÃO" in bar.details.titlebar.title.text()
        assert not bar.grab().isNull() and not bar.details.grab().isNull()
        bar.details.close()
    finally:
        w.screen_bounds = saved


def test_capture_cli_writes_bar_and_panel_png_without_touching_real_settings(tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "EVENT_STORE_DB_PATH")}
    env.update(QT_QPA_PLATFORM="offscreen", APPDATA=str(tmp_path / "appdata"), AGENT_BAR_LOG_DIR=str(tmp_path / "logs"))
    r = subprocess.run([sys.executable, "-m", "agent_bar.demo_scenarios", "--out", str(tmp_path / "out"), "--only", "C"],
                       env=env, cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    assert (tmp_path / "out" / "C.png").stat().st_size > 1000 and (tmp_path / "out" / "C_panel.png").stat().st_size > 1000
    assert not (tmp_path / "appdata" / "agent_bar" / "settings.json").exists()
