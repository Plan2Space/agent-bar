"""MC-14: conectividade real dos agentes locais (Ollama; Codex aposentado em 2026-12-11, ADR 0015), separada de atividade; sem fonte = cinza/UNKNOWN, nunca verde por palpite."""
from agent_bar import collectors as C
from agent_bar.models import Level


def _p(name, cmd=""):
    return C.Proc(1, 0, name, cmd)


def test_ollama_green_only_when_server_answers_and_runner_is_extra_detail():
    ok = C.collect_ollama([_p("ollama.exe", "ollama runner --model x")], probe=lambda: True)
    assert ok.level is Level.GREEN and "runner" in ok.detail
    down = C.collect_ollama([_p("ollama.exe", "ollama runner")], probe=lambda: False)
    assert down.level is Level.GRAY and down.label == "Desligado"       # runner sem servidor nao prova conexao


def test_ollama_probe_failure_is_false_not_exception():
    assert C.probe_ollama("http://127.0.0.1:9/api/version", timeout=0.2) is False


def test_codex_is_no_longer_collected():
    assert not hasattr(C, "collect_codex")


def test_local_activity_reads_ollama_only_when_connected_and_a_live_codex_is_not_indicated():
    from agent_bar.activity import Activity
    from agent_bar.ollama_activity import read_activity
    procs = [_p("ollama.exe", "ollama runner --x")]
    green = C.collect_ollama(procs, probe=lambda: True)
    seen = []

    def reader(table):                                    # o leitor real, com CPU parada e relógio falsos
        seen.append(table)
        return read_activity(table, cpu_sample=lambda pid: (1, 10.0), models=lambda: ["m1"], sleep=lambda s: None,
                             clock=iter([0.0, 1.0]).__next__)

    act = C.local_activity(green, procs, reader)
    assert seen == [procs] and "Codex" not in act
    assert act["Ollama"].state is Activity.IDLE and act["Ollama"].short == "carregado" and "m1" in act["Ollama"].lines[0]
    gray = C.collect_ollama([], probe=lambda: False)
    assert C.local_activity(gray, [_p("codex.exe")]) == {}                  # processo codex vivo: nada na barra
