"""O sino e a engrenagem do canto mostram um ícone de verdade, nunca um glifo que a fonte não tem.

Achado do coordenador nas capturas da F1 (2026-11-28): os dois botões depois de "Avançado" apareciam como quadradinhos
vazios ("▯"). O texto era o emoji 🔔 e o símbolo ⚙, que a Segoe UI não tem; só aparecem se o Windows achar outra fonte.
Agora são ícones SVG tingidos pelo tema (como o botão Temas); o sino mostra só o número ao lado.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication  # noqa: E402

_APP = QApplication.instance() or QApplication([])
STUB = Path(__file__).with_name("fake_acp_agent.py")


LATIN_MAX = 0x024F                                                           # Latim + acentos do português


def _readable(text: str) -> list[str]:
    """Caracteres fora do Latim (emoji, símbolos): os que viram "▯" quando a fonte não tem o glifo."""
    return [c for c in text if ord(c) > LATIN_MAX]


def _visible(btn) -> None:
    """Ícone carregado e, se houver texto, só caracteres que qualquer fonte do Windows tem."""
    assert not btn.icon().isNull(), btn.accessibleName()
    missing = _readable(btn.text())
    assert missing == [], f"{btn.accessibleName()}: glifos fora da fonte {missing!r}"
    assert btn.accessibleName()


def test_the_bell_has_an_icon_and_only_digits_as_text():
    from agent_bar.cockpit.ui.notifications_tab import BellButton
    bell = BellButton()
    try:
        _visible(bell)
        assert bell.text() == ""
        bell.set_count(3, 1)
        _visible(bell)
        assert bell.text() == "3" and "1 pedem ação" in bell.toolTip()
    finally:
        bell.deleteLater()


def test_the_window_corner_buttons_all_show_an_icon_or_readable_text(tmp_path, monkeypatch):
    import agent_bar.cockpit.ui.window as CW
    from agent_bar.cockpit import window_state as WS
    from agent_bar.cockpit.github import GhClient
    from agent_bar.cockpit.profiles import AgentProfile
    monkeypatch.setenv("AGENT_BAR_COCKPIT_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(CW, "screen_rects", lambda: [WS.Rect(0, 0, 2560, 1400)])
    (tmp_path / "ws").mkdir()
    core = SimpleNamespace(settings=SimpleNamespace(bar_enabled=False, notify_human=True), snap=None, runtime_pin=None,
                           worker=SimpleNamespace(refresh=lambda force=False: None), set_bar_enabled=lambda on: None)
    w = CW.CockpitWindow(gh=GhClient(exe=[sys.executable, str(Path(__file__).with_name("fake_gh.py"))]), repos=["o/r"],
                         workspaces_fn=lambda: [tmp_path / "ws"], core=core,
                         profiles_fn=lambda: [AgentProfile("stub", "Stub", (sys.executable, str(STUB)))],
                         window_store=WS.WindowStateStore(tmp_path / "window.json"))
    try:
        _visible(w.notifications.bell)
        _visible(w.gear)
        assert w.gear.text() == "" and w.gear.accessibleName() == "Configurações"
        for btn in (w.overview_btn, w.themes_btn, w.advanced_btn):           # os de texto: só Latim
            assert _readable(btn.text()) == [], btn.text()
    finally:
        w.shutdown()
        w.deleteLater()
