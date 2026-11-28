"""Parar enquanto o agente ainda conecta não pode deixar o pedido ir depois.

Causa do flaky de test_chat_sessions (`test_two_conversations_run_at_the_same_time_each_with_its_own_agent`, máquina
carregada): o `stop()` chegava antes da sessão existir; o cancel sem sessão era descartado e o pedido guardado
(`pending_prompt`) saía assim que a conexão terminava, rodando o turno inteiro. No app é o mesmo: o Felipe aperta Parar
durante "conectando…" e o agente recebe o pedido mesmo assim.
"""
from __future__ import annotations

import concurrent.futures as cf
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication  # noqa: E402

_APP = QApplication.instance() or QApplication([])


class SlowConnect:
    """Cliente de provedor cuja conexão só termina quando o teste manda."""
    instances: list = []

    def __init__(self, *_a, **_kw):
        self.connected = cf.Future()
        self.prompts: list[str] = []
        SlowConnect.instances.append(self)

    def connect(self, _sid=None):
        return self.connected

    def prompt(self, text):
        self.prompts.append(text)
        f = cf.Future()
        f.set_result({"stopReason": "end_turn"})
        return f

    def cancel(self):
        f = cf.Future()
        f.set_result(None)
        return f

    def close(self):
        f = cf.Future()
        f.set_result(None)
        return f


def pump(n: int = 20) -> None:
    for _ in range(n):
        _APP.processEvents()


def test_stop_while_connecting_drops_the_held_request_and_nothing_is_sent_later(tmp_path, monkeypatch):
    from agent_bar.cockpit.profiles import AgentProfile
    from agent_bar.cockpit.store import ChatStore
    from agent_bar.cockpit.ui.chat import ChatView
    monkeypatch.setenv("AGENT_BAR_COCKPIT_DATA", str(tmp_path / "data"))
    (tmp_path / "ws").mkdir()
    SlowConnect.instances.clear()
    prof = AgentProfile("ollama", "Ollama", ("python",), adapter="ollama")
    monkeypatch.setattr(AgentProfile, "available", lambda self: (True, ""))
    v = ChatView(ChatStore(tmp_path / "data"), provider_factory=SlowConnect, profiles_fn=lambda: [prof],
                 workspaces_fn=lambda: [tmp_path / "ws"])
    try:
        v.send("um pedido demorado")
        assert v.busy and v.pending_prompt                                     # ainda conectando: pedido guardado
        v.stop()
        assert not v.busy and v.pending_prompt is None                         # parou de verdade, sem esperar a conexão
        client = SlowConnect.instances[-1]
        client.connected.set_result({"agent": {}, "session_id": "s-1", "modes": {}, "config_options": []})
        pump()
        assert client.prompts == []                                            # antes: o pedido saía aqui
        assert v.input.toPlainText() == "um pedido demorado"                   # o texto volta para a caixa
    finally:
        v.shutdown()
        v.deleteLater()
