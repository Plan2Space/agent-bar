"""Testes sem rede (correção C1/F1 do relatório da cota REST, 2026-11-24).

A suíte gastava ~1.500 chamadas REST do GitHub por rodada: o fixture `gui` subia a coleta REAL. Daqui em diante,
nenhum teste da suíte padrão chama o GitHub nem abre conexão fora da máquina:

- executar o `gh` de verdade (`gh`/`gh.exe`, inclusive pelo caminho absoluto) é recusado com `NetworkForbidden`
  (um `OSError`, que o `run_gh` já transforma em falha) e a tentativa REPROVA o teste no fim;
- abrir socket para fora do loopback (127.0.0.1, ::1, localhost) é recusado do mesmo jeito.

O `gh` falso dos testes (`python tests/cockpit/fake_gh.py`) continua valendo: é o Python, não o `gh`. Teste que precisa
de rede de verdade se marca com `real_network`, `real_github` ou `real_agent` (todos fora da suíte padrão).

Testes com o mesmo resultado em qualquer máquina e em qualquer ordem (agent-bar #328):

- a suíte roda sempre com as fontes do sistema. O Qt offscreen no Windows não acha fonte nenhuma sem `QT_QPA_FONTDIR`:
  cada glifo vira uma caixa, toda largura medida é ficção, e a mesma suíte dava um resultado na máquina que define a
  variável e outro na que não define;
- fonte, paleta, folha de estilo e tema do `QApplication` são de quem os altera: o teste que deixa qualquer um deles
  diferente de como achou é REPROVADO no fim (e o visual é devolvido, para o teste seguinte não herdar o erro);
- janela sem dono que nasce num teste morre com ele. Uma barra criada por um teste seguia viva até o fim da sessão,
  com o painel, o menu da bandeja e dois cronômetros ligados: depois de 214 testes de GUI eram 711 janelas e 392
  cronômetros, todos atendidos a cada `processEvents()` de todo teste seguinte.
"""
from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys

import pytest

if os.name == "nt":                                                                 # antes de existir um QApplication
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

REAL_MARKERS = ("real_network", "real_github", "real_agent")
LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}


class NetworkForbidden(OSError):
    """Rede proibida em teste (sem marcador real_*)."""


ATTEMPTS: list[str] = []


def _is_gh(args) -> bool:
    first = args[0] if isinstance(args, (list, tuple)) and args else args
    if not isinstance(first, (str, os.PathLike)):
        return False
    name = os.path.basename(os.fspath(first)).lower().split()[0] if os.fspath(first).strip() else ""
    return name in ("gh", "gh.exe")


_real_popen_init = subprocess.Popen.__init__
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _host(address) -> str:
    return str(address[0]) if isinstance(address, tuple) and address else str(address)


@pytest.fixture(autouse=True)
def no_host_state(tmp_path_factory, monkeypatch):
    """Teste nao le estado real da maquina: transcricoes do Claude e sessoes P2S apontam para pastas vazias."""
    empty = tmp_path_factory.mktemp("host")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(empty / "claude"))
    monkeypatch.setenv("AGENT_BAR_P2S_ROOT", str(empty / "p2s"))
    monkeypatch.setenv("AGENT_BAR_CLAUDE_TASKS", str(empty / "tasks"))
    monkeypatch.setenv("AGENT_BAR_SETTINGS", str(empty / "settings.json"))   # nenhum teste grava o settings.json real do dono
    monkeypatch.delenv("AGENT_BAR_GPU_DB", raising=False)
    from agent_bar import collectors, gpu_telemetry  # coleta nao consulta a GPU real: UNKNOWN
    monkeypatch.setattr(collectors, "_GPU", gpu_telemetry.GpuMeter(arbiter=lambda: None, exe=lambda: None))


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    allowed = any(request.node.get_closest_marker(m) for m in REAL_MARKERS)
    if allowed:
        yield
        return
    ATTEMPTS.clear()

    def popen_init(self, args, *a, **kw):
        if _is_gh(args):
            ATTEMPTS.append(f"gh {' '.join(map(str, args[1:])) if isinstance(args, (list, tuple)) else args}")
            raise NetworkForbidden("rede proibida em teste: executar o gh de verdade")
        return _real_popen_init(self, args, *a, **kw)

    def guard(real):
        def connect(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6) and _host(address) not in LOOPBACK:
                ATTEMPTS.append(f"socket {address!r}")
                raise NetworkForbidden(f"rede proibida em teste: conexão a {address!r}")
            return real(self, address)
        return connect

    monkeypatch.setattr(subprocess.Popen, "__init__", popen_init)
    monkeypatch.setattr(socket.socket, "connect", guard(_real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(_real_connect_ex))
    yield
    tried, ATTEMPTS[:] = list(ATTEMPTS), []
    check_attempts(tried)


def check_attempts(tried: list[str]) -> None:
    """Reprova o teste que tentou usar a rede, mesmo que a recusa tenha sido engolida pelo código testado."""
    assert not tried, f"o teste tentou usar a rede (sem marcador real_*): {tried[:5]}"


@pytest.fixture(autouse=True)
def _no_real_ollama_probe(monkeypatch, request):
    """A suíte não toca a rede: o probe real do Ollama só roda no teste que o exercita de propósito."""
    if "test_local_agents" in request.node.nodeid:
        return
    from agent_bar import collectors
    monkeypatch.setattr(collectors, "probe_ollama", lambda *a, **k: False)


# ---------------------------------------------------------------------------------------- visual do QApplication
SCREEN_FONTS = ("Arial", "Segoe UI")       # a que o Qt offscreen resolve com as fontes do Windows, e a do app no Windows
_LOOK = pytest.StashKey[object]()


def qt_app():
    """O `QApplication` da sessão, ou `None`. Não importa o Qt por causa disso: teste que não usa Qt não paga por ele."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    return widgets.QApplication.instance() if widgets is not None else None


def qt_look() -> dict | None:
    """O que um teste pode deixar para o seguinte no `QApplication`: fonte, paleta, folha de estilo e o tema na tela
    do gerenciador do processo. `None` sem `QApplication`."""
    app = qt_app()
    if app is None:
        return None
    mgr = getattr(sys.modules.get("agent_bar.cockpit.ui.theme.qt"), "_MANAGER", None)
    return {"fonte": app.font(), "paleta": app.palette(), "folha de estilo": app.styleSheet(),
            "gerenciador de tema": mgr, "tema": None if mgr is None else mgr.current.key}


def look_changes(before: dict | None, after: dict | None) -> list[str]:
    """Nomes do que mudou entre dois `qt_look()`. Criar o gerenciador do processo no tema padrão não é mudança: é o
    que o app faz na primeira janela."""
    if before is None or after is None:                                           # sem QApplication antes: não há com o que comparar
        return []
    changed = [k for k in ("fonte", "paleta", "folha de estilo") if before[k] != after[k]]
    old, new = before["gerenciador de tema"], after["gerenciador de tema"]
    if old is None and new is not None:
        default = sys.modules["agent_bar.cockpit.ui.theme.catalog"].DEFAULT
        changed += ["tema"] if after["tema"] != default else []
    elif old is not new:
        changed.append("gerenciador de tema")
    elif before["tema"] != after["tema"]:
        changed.append("tema")
    return changed


def restore_look(before: dict) -> None:
    """Devolve ao `QApplication` o visual de `before`: o tema primeiro, porque aplicar um tema troca paleta e fonte."""
    app = qt_app()
    theme = sys.modules.get("agent_bar.cockpit.ui.theme.qt")
    old = before["gerenciador de tema"]
    left = getattr(theme, "_MANAGER", None)
    if left is not old:                                                           # trocaram o gerenciador do processo e não devolveram
        theme._MANAGER = old
        if left is not None:
            left.close()                                                          # senão o filtro dele segue no QApplication
    if old is not None and old.current.key != before["tema"]:
        old.apply(sys.modules["agent_bar.cockpit.ui.theme.catalog"].get(before["tema"]))
    app.setPalette(before["paleta"])
    app.setStyleSheet(before["folha de estilo"])
    app.setFont(before["fonte"])


def settle_look(before: dict | None) -> list[str]:
    """Devolve o visual de `before` se ele mudou, e diz o que tinha mudado."""
    changed = look_changes(before, qt_look())
    if changed:
        restore_look(before)
    return changed


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    item.stash[_LOOK] = qt_look()                                                 # antes de qualquer fixture do teste
    return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    """Roda por fora de todos os fixtures: quando compara, cada um já desfez o que fez (o `monkeypatch` inclusive).
    A foto de antes é de antes dos fixtures do teste; um fixture de módulo ou de sessão que mudasse o visual por mais de
    um teste não é previsto, e a guarda acusaria o primeiro teste que o usasse."""
    before = item.stash.get(_LOOK, None)
    try:
        result = yield
    except BaseException:
        settle_look(before)                                                       # o erro do teardown já reprova o teste; o visual não vaza
        raise
    changed = settle_look(before)
    if changed:
        raise AssertionError(f"o teste deixou o QApplication diferente de como achou ({', '.join(changed)}); quem altera "
                             "fonte, paleta, folha de estilo ou tema devolve no fim. O visual foi restaurado para o teste "
                             "seguinte.")
    return result


@pytest.fixture(params=SCREEN_FONTS)
def screen_font(request):
    """A fonte do `QApplication` durante um teste: uma fonte de tela de verdade, para que a largura medida seja a que o
    dono vê. Cada teste que a pede roda nas duas: Arial (a que o Qt offscreen resolve) e Segoe UI (a do app)."""
    from PySide6.QtGui import QFont, QFontInfo
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    old = app.font()
    font = QFont(request.param, 9)
    assert QFontInfo(font).family() == request.param, f"a sessão do Qt não tem a fonte {request.param}"
    app.setFont(font)
    try:
        yield request.param
    finally:
        app.setFont(old)


# ------------------------------------------------------------------------------------------------ janelas do teste
def own_windows(app) -> dict:
    """As janelas sem dono do `QApplication`, pelo endereço do objeto do Qt (o embrulho Python da mesma janela pode ser
    outro a cada consulta). Janela com dono morre com ele e não entra aqui."""
    import shiboken6
    return {shiboken6.getCppPointer(w)[0]: w for w in app.topLevelWidgets() if w.parent() is None}


@contextlib.contextmanager
def returning_windows():
    """No fim, destrói as janelas sem dono que nasceram aqui dentro e, com elas, os cronômetros que carregam."""
    app = qt_app()
    before = set(own_windows(app)) if app is not None else set()
    try:
        yield
    finally:
        app = qt_app()
        born = [w for ptr, w in own_windows(app).items() if ptr not in before] if app is not None else []
        for w in born:
            w.deleteLater()
        if born:
            core = sys.modules["PySide6.QtCore"]
            core.QCoreApplication.sendPostedEvents(None, core.QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def no_window_outlives_its_test():
    """A barra (ou qualquer janela) que um teste cria é dele: no fim ela é destruída, em vez de seguir viva, com os
    cronômetros ligados, por baixo de todos os testes seguintes. As de fixture de módulo ou de sessão nascem antes
    deste fixture e ficam."""
    with returning_windows():
        yield
