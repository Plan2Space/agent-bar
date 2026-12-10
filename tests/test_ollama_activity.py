"""Atividade do Ollama: medida pela CPU do runner; carregado não é ocioso; sem prova o estado é desconhecido."""
from __future__ import annotations

import datetime as dt
import os

import pytest

from agent_bar import ollama_activity as oa
from agent_bar.activity import Activity
from agent_bar.collectors import Proc
from agent_bar.models import AgentStatus, Level
from agent_bar.window import agent_subline, agent_tooltip

SERVER = Proc(10, 1, "ollama.exe", "ollama.exe serve")
RUNNER = Proc(20, 10, "llama-server.exe", "llama-server.exe --model x --port 1")
SECOND = Proc(21, 10, "llama-server.exe", "llama-server.exe --model y --port 2")


def _read(samples: dict, models, procs=(SERVER, RUNNER)):
    """`samples`: por PID, as duas leituras (criação, segundos de CPU) separadas por 1 s de relógio falso."""
    reads = {pid: iter(pair) for pid, pair in samples.items()}
    ticks = iter([100.0, 101.0])
    return oa.read_activity(list(procs), cpu_sample=lambda pid: next(reads[pid]), models=lambda: models,
                            sleep=lambda s: None, clock=lambda: next(ticks), wall=lambda: 5000.0)


def _cpu(percent: float, born: int = 1):
    return [(born, 10.0), (born, 10.0 + percent / 100)]


def test_a_busy_runner_is_inference_in_progress_with_its_evidence():
    a = _read({20: _cpu(100)}, ["llama3.1:8b"])
    assert a.state is Activity.RUNNING and agent_subline(a) == "ativo" and a.at == 5000.0
    assert "inferência em curso · CPU do runner 100% de um núcleo" in a.lines[0]


def test_a_loaded_model_with_a_still_cpu_says_loaded_and_names_the_limit():
    a = _read({20: _cpu(0)}, ["llama3.1:8b"])
    assert a.state is Activity.IDLE and agent_subline(a) == "carregado"
    assert "llama3.1:8b" in a.lines[0] and oa.LIMITATION in a.lines


@pytest.mark.parametrize("percent, state", [
    (oa.IDLE_MAX_PCT - 1, Activity.IDLE), (oa.IDLE_MAX_PCT + 1, Activity.UNKNOWN), (25.0, Activity.UNKNOWN),
    (oa.BUSY_MIN_PCT - 1, Activity.UNKNOWN), (oa.BUSY_MIN_PCT + 1, Activity.RUNNING),
])
def test_between_still_and_busy_the_state_is_undetermined(percent, state):
    a = _read({20: _cpu(percent)}, ["m"])
    assert a.state is state
    if state is Activity.UNKNOWN:
        assert agent_subline(a) == "indeterminado"


def test_a_runner_the_server_does_not_list_does_not_spin_the_ring():
    a = _read({20: _cpu(100)}, [])
    assert a.state is Activity.UNKNOWN and agent_subline(a) == "indeterminado"
    assert "não confirmado" in a.lines[0]


@pytest.mark.parametrize("pair", [
    [None, (1, 11.0)],                       # sem a primeira amostra (processo recém-criado)
    [(1, 10.0), None],                       # sumiu no meio
    [(1, 10.0), (2, 12.0)],                  # outro processo reaproveitou o PID: não é um pico de 200 %
    [(1, 10.0), (1, 9.0)],                   # contador recuou: nunca vira número negativo
], ids=["no-first", "gone", "pid-reused", "counter-back"])
def test_a_sample_that_cannot_be_compared_is_no_reading(pair):
    a = _read({20: pair}, ["m"])
    assert a.state is Activity.UNKNOWN and agent_subline(a) == "sem leitura"
    assert not any("%" in line for line in a.lines)


def test_one_unreadable_runner_prevents_saying_the_others_are_all_still():
    a = _read({20: _cpu(0), 21: [None, None]}, ["m"], (SERVER, RUNNER, SECOND))
    assert a.state is Activity.UNKNOWN


def test_one_busy_runner_is_enough_even_with_another_unreadable():
    a = _read({20: _cpu(100), 21: [None, None]}, ["m"], (SERVER, RUNNER, SECOND))
    assert a.state is Activity.RUNNING


def test_no_process_table_is_unknown_never_idle():
    a = oa.read_activity(None, wall=lambda: 1.0)
    assert a.state is Activity.UNKNOWN and agent_subline(a) == "sem leitura"


@pytest.mark.parametrize("models, state, word", [
    ([], Activity.IDLE, "ocioso"), (["m"], Activity.UNKNOWN, "carregado"), (None, Activity.UNKNOWN, "sem leitura"),
], ids=["server-says-none", "server-lists-a-model", "server-silent"])
def test_without_a_runner_in_the_table_the_server_is_asked(models, state, word):
    a = oa.read_activity([SERVER], cpu_sample=lambda pid: pytest.fail("não há runner para medir"), models=lambda: models,
                         wall=lambda: 1.0)
    assert a.state is state and agent_subline(a) == word


def test_the_server_not_answering_still_uses_the_cpu():
    assert _read({20: _cpu(100)}, None).state is Activity.RUNNING


def test_the_tooltip_uses_the_same_word_as_the_bar():
    a = _read({20: _cpu(0)}, ["m"])
    tip = agent_tooltip(AgentStatus("Ollama", Level.GREEN, "Conectado", "x"), a)
    assert "— carregado" in tip and "ocioso" not in tip


@pytest.mark.parametrize("samples, models", [
    (_cpu(0), ["m"]), (_cpu(100), ["m"]), (_cpu(25), ["m"]), (_cpu(100), []), ([None, None], ["m"]),
], ids=["loaded", "active", "undetermined", "unlisted", "unreadable"])
def test_an_old_reading_loses_its_own_word(samples, models):
    a = _read({20: samples}, models)
    old = a.aged(a.at + 3600, 60)
    assert old.state is Activity.STALE and old.word() is None and agent_subline(old) == "sem leitura"


@pytest.mark.parametrize("samples, models", [
    (_cpu(0), ["m"]), (_cpu(100), ["m"]), (_cpu(25), ["m"]), ([None, None], ["m"]),
], ids=["loaded", "active", "undetermined", "unreadable"])
def test_every_reading_says_the_same_word_on_the_bar_and_in_the_tooltip(samples, models):
    a = _read({20: samples}, models)
    tip = agent_tooltip(AgentStatus("Ollama", Level.GREEN, "Conectado", "x"), a)
    assert f"— {agent_subline(a)}" in tip


def test_a_pid_reused_between_the_table_and_the_sample_is_no_reading():
    listed = Proc(20, 10, "llama-server.exe", "llama-server.exe", "2026-12-01T10:00:00+00:00")
    born = int((dt.datetime(2026, 12, 1, 10, 0, tzinfo=dt.timezone.utc).timestamp() + oa.FILETIME_EPOCH_S) * 1e7)
    same = _read({20: _cpu(100, born)}, ["m"], (SERVER, listed))
    other = _read({20: _cpu(100, born + 600 * 10**7)}, ["m"], (SERVER, listed))       # nasceu 10 min depois da tabela
    assert same.state is Activity.RUNNING and other.state is Activity.UNKNOWN


@pytest.mark.parametrize("proc, counts", [
    (Proc(20, 10, "llama-server.exe", "llama-server.exe"), True),                                  # filho do servidor
    (Proc(20, 99, "llama-server.exe", "llama-server.exe --model E:/x/ollama/blobs/a"), True),      # pasta do Ollama
    (Proc(20, 99, "llama-server.exe", r"llama-server.exe --model C:\u\.ollama\models\a"), True),
    (Proc(20, 99, "llama-server.exe", "llama-server.exe --model E:/ollama-backup/a.gguf"), False),  # só o nome parecido
    (Proc(20, 99, "llama-server.exe", "llama-server.exe --model E:/meus/modelos/a.gguf"), False),  # llama.cpp de outra origem
    (Proc(20, 10, "ollama.exe", "ollama.exe runner --model x"), True),                             # versões antigas
    (Proc(20, 10, "notepad.exe", "ollama runner"), False),
])
def test_only_ollama_runners_count(proc, counts):
    assert (proc in oa.runners([SERVER, proc])) is counts


@pytest.mark.skipif(os.name != "nt", reason="API do Windows")
def test_the_windows_cpu_reading_works_on_this_process():
    first = oa.process_cpu_sample(os.getpid())
    sum(i * i for i in range(2_000_000))
    second = oa.process_cpu_sample(os.getpid())
    assert first is not None and second[0] == first[0] and second[1] > first[1]
