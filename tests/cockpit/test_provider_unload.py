"""Fase 1 (árbitro de GPU): fechar a última conversa com um modelo local o descarrega; outra conversa no mesmo modelo
segura. Adaptador falso, sem Ollama e sem GPU."""
from __future__ import annotations

import itertools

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


def _client(adapter, model="llama3.1:8b"):
    c = ProviderClient(adapter, model_id=model)
    c.connect().result(5)
    return c


def test_closing_the_last_conversation_unloads_its_model():
    ProviderClient._models_in_use.clear()
    a = FakeAdapter()
    _client(a).close().result(5)
    assert a.unloaded == ["llama3.1:8b"] and a.disconnected


def test_a_model_still_used_by_another_conversation_stays_loaded():
    ProviderClient._models_in_use.clear()
    a, b = FakeAdapter(), FakeAdapter()
    ca, cb = _client(a), _client(b)
    ca.close().result(5)
    assert a.unloaded == []
    cb.close().result(5)
    assert b.unloaded == ["llama3.1:8b"]


def test_switching_model_unloads_the_old_one_and_closing_unloads_the_new():
    ProviderClient._models_in_use.clear()
    a = FakeAdapter()
    c = _client(a)
    c.set_config_option("model", "qwen3:8b").result(5)
    assert ProviderClient._models_in_use == {"qwen3:8b": 1} and a.unloaded == ["llama3.1:8b"]
    c.close().result(5)
    assert a.unloaded == ["llama3.1:8b", "qwen3:8b"]


def test_an_adapter_without_unload_still_closes():
    ProviderClient._models_in_use.clear()
    a = FakeAdapter(with_unload=False)
    _client(a).close().result(5)
    assert a.disconnected
