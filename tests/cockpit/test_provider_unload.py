"""Fase 1 (árbitro de GPU): fechar a última conversa com um modelo local o descarrega; outra conversa no mesmo modelo
segura. Adaptador falso, sem Ollama e sem GPU."""
from __future__ import annotations

import itertools
import threading

import pytest

from agent_bar.cockpit.provider_client import ProviderClient
from agent_bar.platform.adapter import SessionRequest

_ids = itertools.count()


class FakeAdapter:
    adapter_id = "fake"

    def __init__(self, with_unload: bool = True) -> None:
        self.unloaded: list[str] = []
        self.disconnected = False
        if not with_unload:
            self.unload = None

    def connect(self):
        pass

    def disconnect(self):
        self.disconnected = True

    def list_models(self):
        return [{"model_id": m, "display_name": m, "effort_levels": []} for m in ("llama3.1:8b", "qwen3:8b")]

    def create_session(self, request: SessionRequest):
        return {"session_id": f"s{next(_ids)}", "model_accepted": request.model_id or "llama3.1:8b"}

    def unload(self, model_id):                                              # noqa: F811 - sobrescrito por instância
        self.unloaded.append(model_id)
        return True


@pytest.fixture(autouse=True)
def _fresh_counts():
    """A contagem é do processo: zera antes e depois, para nenhum outro teste vazar nela (nem receber vazamento)."""
    ProviderClient._models_in_use.clear()
    yield
    ProviderClient._models_in_use.clear()


class SlowOpenAdapter(FakeAdapter):
    """create_session espera o teste liberar: dá para fechar a conversa no meio do connect."""

    def __init__(self) -> None:
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def create_session(self, request: SessionRequest):
        self.entered.set()
        self.release.wait(5)
        return super().create_session(request)


class FailingUnloadAdapter(FakeAdapter):
    def unload(self, model_id):
        raise OSError("ollama fora do ar")


def _client(adapter, model="llama3.1:8b"):
    c = ProviderClient(adapter, model_id=model)
    c.connect().result(5)
    return c


def test_closing_the_last_conversation_unloads_its_model():
    a = FakeAdapter()
    _client(a).close().result(5)
    assert a.unloaded == ["llama3.1:8b"] and a.disconnected


def test_a_model_still_used_by_another_conversation_stays_loaded():
    a, b = FakeAdapter(), FakeAdapter()
    ca, cb = _client(a), _client(b)
    ca.close().result(5)
    assert a.unloaded == []
    cb.close().result(5)
    assert b.unloaded == ["llama3.1:8b"]


def test_switching_model_unloads_the_old_one_and_closing_unloads_the_new():
    a = FakeAdapter()
    c = _client(a)
    c.set_config_option("model", "qwen3:8b").result(5)
    assert ProviderClient._models_in_use == {"qwen3:8b": 1} and a.unloaded == ["llama3.1:8b"]
    c.close().result(5)
    assert a.unloaded == ["llama3.1:8b", "qwen3:8b"]


def test_an_adapter_without_unload_still_closes():
    a = FakeAdapter(with_unload=False)
    _client(a).close().result(5)
    assert a.disconnected


def test_closing_during_connect_does_not_leak_the_count_and_unloads():
    a = SlowOpenAdapter()
    c = ProviderClient(a, model_id="llama3.1:8b")
    pending = c.connect()
    assert a.entered.wait(5)
    c.close().result(5)                                                      # fecha antes da sessão existir
    a.release.set()
    pending.result(5)
    assert ProviderClient._models_in_use == {}
    assert a.unloaded == ["llama3.1:8b"]


def test_closing_during_connect_keeps_a_model_another_conversation_uses():
    other = _client(FakeAdapter())
    a = SlowOpenAdapter()
    c = ProviderClient(a, model_id="llama3.1:8b")
    pending = c.connect()
    assert a.entered.wait(5)
    c.close().result(5)
    a.release.set()
    pending.result(5)
    assert ProviderClient._models_in_use == {"llama3.1:8b": 1} and a.unloaded == []
    other.close().result(5)


def test_an_unload_is_skipped_when_the_model_was_reopened_meanwhile():
    a = FakeAdapter()
    _client(a).close().result(5)
    a.unloaded.clear()
    b = _client(FakeAdapter())                                               # reabriu antes do pedido de unload sair
    ProviderClient(a)._unload_if_unused("llama3.1:8b")
    assert a.unloaded == []
    b.close().result(5)


def test_a_failed_unload_does_not_break_the_model_switch():
    a = FailingUnloadAdapter()
    c = _client(a)
    c.set_config_option("model", "qwen3:8b").result(5)
    assert c.session["model_accepted"] == "qwen3:8b"
    assert c.config_options[0]["currentValue"] == "qwen3:8b"
    c.close().result(5)
    assert a.disconnected
