"""Linha de lock honesta: SketchUp/V-Ray vivo sem `sketchup.lock` nunca sai como "livre" verde."""
from __future__ import annotations

import datetime as dt

from PySide6.QtWidgets import QLabel

from agent_bar.activity import EngineRun
from agent_bar.p2s_sessions import LockRow, P2SView
from agent_bar.panel_cards import BADGE_BUSY, BADGE_FREE, lock_states
from agent_bar.window import p2s_strip_text
from tests.test_agent_bar import gui, snap  # noqa: F401

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
SKETCHUP = EngineRun("sketchup", "SketchUp", 2808, None)
VRAY = EngineRun("vray", "V-Ray", 1260, None)


def _sketchup_row(view, engines):
    return lock_states(view, NOW, engines)[0]


def test_a_live_sketchup_without_lock_shows_both_facts_in_attention_style():
    _, state, detail, style = _sketchup_row(P2SView(root="x"), [SKETCHUP])
    assert (state, detail, style) == ("sem lock", "sem lock declarado · SketchUp aberto, PID 2808", BADGE_BUSY)


def test_a_live_vray_without_lock_is_not_free_either():
    _, state, detail, _ = _sketchup_row(P2SView(root="x"), [VRAY])
    assert state == "sem lock" and "V-Ray rodando, PID 1260" in detail


def test_the_declared_lock_wins_over_the_process():
    view = P2SView(root="x", locks=[LockRow("sketchup.lock", "S1", NOW - dt.timedelta(minutes=3))])
    _, state, detail, _ = _sketchup_row(view, [SKETCHUP])
    assert state == "ocupado" and "S1" in detail


def test_without_a_sketchup_or_vray_process_the_row_is_free():
    other = EngineRun("blender", "Blender", 9, None)
    assert [(r[1], r[3]) for r in lock_states(P2SView(root="x"), NOW, [other])] == [("livre", BADGE_FREE)] * 2


def test_the_gpu_lock_row_does_not_change_with_a_sketchup_process():
    assert lock_states(P2SView(root="x"), NOW, [SKETCHUP])[1][1] == "livre"


def test_an_unread_process_table_does_not_claim_free():
    _, state, detail, style = _sketchup_row(P2SView(root="x"), None)
    assert state == "sem leitura" and "processos não lidos" in detail and style != BADGE_FREE


def test_the_bar_chip_and_its_tooltip_say_it():
    text, tip = p2s_strip_text(P2SView(root="r"), True, [SKETCHUP])
    assert text.endswith("SketchUp sem lock") and "sem lock declarado · SketchUp aberto, PID 2808" in tip
    assert "locks: livres" not in tip


def test_the_tooltip_does_not_say_free_when_locks_are_hidden_from_the_chip():
    view = P2SView(root="r", locks=[LockRow("gpu.lock", "S9", NOW)])
    text, tip = p2s_strip_text(view, False, [])
    assert text == "Sessões 0" and "gpu.lock: S9" in tip and "locks: livres" not in tip


def test_the_panel_card_gets_the_processes_from_the_snapshot(gui):  # noqa: F811
    bar, app, tmp = gui
    s = snap(tmp)
    s.p2s, s.engines = P2SView(root="x"), [SKETCHUP]
    bar.on_snapshot(s)
    bar.toggle_details()
    tips = [w.toolTip() for w in bar.details.locks_card.findChildren(QLabel)]
    assert "sem lock declarado · SketchUp aberto, PID 2808" in tips
