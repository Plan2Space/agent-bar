"""Atividade do Ollama: medida pela CPU do runner; carregado não é ocioso; sem leitura nunca vira "ocioso"."""
from __future__ import annotations

import datetime as dt
import os

import pytest

from agent_bar import ollama_activity as oa
from agent_bar import trace_view as tv
from agent_bar.activity import Activity
from agent_bar.collectors import Proc
from agent_bar.window import agent_subline

SERVER = Proc(10, 1, "ollama.exe", "ollama.exe serve")
RUNNER = Proc(20, 10, "llama-server.exe", "llama-server.exe --model x --port 1")


def _read(cpu_seconds: list[float | None], models, procs=(SERVER, RUNNER)):
    """Duas leituras de CPU separadas por 1 s de relógio falso."""
    reads = iter(cpu_seconds)
    ticks = iter([100.0, 101.0])
    return oa.read_activity(list(procs), cpu_time=lambda pid: next(reads), models=lambda: models, sleep=lambda s: None,
                            clock=lambda: next(ticks), wall=lambda: 5000.0)


def test_a_busy_runner_is_inference_in_progress_with_its_evidence():
    a = _read([10.0, 11.0], ["llama3.1:8b"])
    assert a.state is Activity.RUNNING and agent_subline(a) == "ativo" and a.at == 5000.0
    assert "inferência em curso · CPU do runner 100%" in a.lines[0]


def test_a_loaded_model_without_work_is_its_own_state():
    a = _read([10.0, 10.0], ["llama3.1:8b"])
    assert a.state is Activity.IDLE and agent_subline(a) == "carregado"
    assert "llama3.1:8b" in a.lines[0]


def test_a_runner_the_server_does_not_list_yet_is_loading():
    a = _read([10.0, 10.02], [])
    assert a.state is Activity.RUNNING and agent_subline(a) == "carregando"


def test_unreadable_cpu_is_unknown_never_idle():
    a = _read([None, None], ["llama3.1:8b"])
    assert a.state is Activity.UNKNOWN and agent_subline(a) == "sem leitura"
    assert any("sem leitura de atividade" in x for x in a.lines)


def test_no_process_table_is_unknown_never_idle():
    a = oa.read_activity(None, wall=lambda: 1.0)
    assert a.state is Activity.UNKNOWN and agent_subline(a) == "sem leitura"


def test_without_a_runner_it_is_idle_and_nothing_is_sampled():
    a = oa.read_activity([SERVER], cpu_time=lambda pid: pytest.fail("não há runner para medir"),
                         models=lambda: pytest.fail("não precisa perguntar"), wall=lambda: 1.0)
    assert a.state is Activity.IDLE and agent_subline(a) == "ocioso"


def test_the_server_not_answering_still_uses_the_cpu():
    assert _read([10.0, 11.0], None).state is Activity.RUNNING


@pytest.mark.parametrize("proc, counts", [
    (Proc(20, 10, "llama-server.exe", "llama-server.exe"), True),                                  # filho do servidor
    (Proc(20, 99, "llama-server.exe", "llama-server.exe --model E:/x/ollama/blobs/a"), True),      # caminho do Ollama
    (Proc(20, 99, "llama-server.exe", "llama-server.exe --model E:/meus/modelos/a.gguf"), False),  # llama.cpp de outra origem
    (Proc(20, 10, "ollama.exe", "ollama.exe runner --model x"), True),                             # versões antigas
    (Proc(20, 10, "notepad.exe", "ollama runner"), False),
])
def test_only_ollama_runners_count(proc, counts):
    assert (proc in oa.runners([SERVER, proc])) is counts


@pytest.mark.skipif(os.name != "nt", reason="API do Windows")
def test_the_windows_cpu_reading_works_on_this_process():
    first = oa.process_cpu_seconds(os.getpid())
    sum(i * i for i in range(2_000_000))
    assert first is not None and oa.process_cpu_seconds(os.getpid()) > first


def test_an_open_runtime_span_is_not_claimed_to_be_running():
    start = dt.datetime(2026, 12, 1, 10, 0, tzinfo=dt.timezone.utc)
    span = {"span_id": "a", "parent_id": None, "name": "local_inference", "stage": "inference",
            "start": "2026-12-01T10:00:00+00:00", "end": None, "seen": start, "outcome": None}
    w = tv.build_waterfall([span], start + dt.timedelta(hours=3), runtime=True)
    assert [r.state for r in w.rows] == ["open"]
    assert "em curso ou interrompido" in tv.waterfall_html(w, render=False)
