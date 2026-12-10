"""MC-14: conectividade real de Ollama/Codex, separada de atividade; sem fonte = cinza/UNKNOWN, nunca verde por palpite."""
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


def test_codex_never_green_without_login_evidence():
    assert C.collect_codex(None).level is Level.GRAY
    assert C.collect_codex([], installed=lambda: False).label == "Nao instalado"
    assert C.collect_codex([_p("codex.exe")], installed=lambda: True).level is Level.YELLOW
    assert C.collect_codex([], installed=lambda: True).label == "Login nao verificado"


def test_local_activity_reads_ollama_only_when_connected_and_codex_alive_is_unknown():
    from agent_bar.activity import Activity
    from agent_bar.ollama_activity import read_activity
    procs = [_p("ollama.exe", "ollama runner --x")]
    green = C.collect_ollama(procs, probe=lambda: True)
    seen = []

    def reader(table):                                    # o leitor real, com CPU parada e relógio falsos
        seen.append(table)
        return read_activity(table, cpu_sample=lambda pid: (1, 10.0), models=lambda: ["m1"], sleep=lambda s: None,
                             clock=iter([0.0, 1.0]).__next__)

    act = C.local_activity(green, C.collect_codex([], installed=lambda: False), procs, reader)
    assert seen == [procs] and "Codex" not in act
    assert act["Ollama"].state is Activity.IDLE and act["Ollama"].short == "carregado" and "m1" in act["Ollama"].lines[0]
    gray = C.collect_ollama([], probe=lambda: False)
    assert "Ollama" not in C.local_activity(gray, C.collect_codex([_p("codex.exe")], installed=lambda: True), [_p("codex.exe")])
    alive = C.local_activity(gray, C.collect_codex([_p("codex.exe")], installed=lambda: True), [_p("codex.exe")])
    assert alive["Codex"].state is Activity.UNKNOWN
