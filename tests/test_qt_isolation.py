"""O que um teste não pode deixar para o seguinte, e as guardas de tests/conftest.py que cuidam disso (agent-bar #328).

- O visual do `QApplication`. Dois testes de tema deixavam a suíte inteira, dali em diante, no tema claro e em Segoe UI:
  três testes de largura da barra passavam ou falhavam conforme a ordem. A guarda reprova quem deixa e devolve o visual.
- As janelas. Cada barra criada por um teste seguia viva, com os cronômetros ligados, até o fim da sessão.
- As fontes. Sem as fontes do sistema, cada glifo é uma caixa e toda largura medida é ficção.

Aqui cada coisa que as guardas prometem ver é feita de propósito, para elas não virarem enfeite sem ninguém notar.
"""
from __future__ import annotations

import os
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6  # noqa: E402
from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontInfo, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from agent_bar.cockpit.ui.theme import catalog as C  # noqa: E402
from agent_bar.cockpit.ui.theme import qt as Q  # noqa: E402
from tests import conftest as guard  # noqa: E402

_APP = QApplication.instance() or QApplication([])
OTHER = next(t for t in C.THEMES if t.key != C.DEFAULT)


def _own_manager() -> Q.ThemeManager:
    return Q.ThemeManager(load_key=lambda: C.DEFAULT, save_key=lambda _k: None, app=_APP)


def _leave_font() -> None:
    font = QFont(_APP.font())
    font.setPointSize(font.pointSize() + 7)
    _APP.setFont(font)


def _leave_palette() -> None:
    palette = QPalette(_APP.palette())
    palette.setColor(QPalette.ColorRole.Window, QColor("#123456"))
    _APP.setPalette(palette)


def _leave_style_sheet() -> None:
    _APP.setStyleSheet("QLabel { color: #123456; }")


def _leave_theme() -> None:
    Q.manager().apply(OTHER)                                                       # o gerenciador do processo fica noutro tema


def _leave_another_manager() -> None:
    Q._MANAGER = _own_manager()                                                    # trocado e nunca devolvido


LEAKS = {"fonte": _leave_font, "paleta": _leave_palette, "folha de estilo": _leave_style_sheet, "tema": _leave_theme,
         "gerenciador de tema": _leave_another_manager}


def test_the_test_session_has_real_fonts():
    families = set(QFontDatabase.families())
    assert families, "o Qt da suíte não tem fonte nenhuma: toda largura medida seria ficção"
    assert QFontInfo(_APP.font()).family() in families                             # a fonte padrão é uma fonte de verdade
    if os.name == "nt":
        assert set(guard.SCREEN_FONTS) <= families                                 # as duas em que as larguras são medidas


@pytest.mark.parametrize("what", sorted(LEAKS))
def test_the_guard_sees_what_a_test_left_behind_and_puts_it_back(what, monkeypatch):
    mine = _own_manager()
    monkeypatch.setattr(Q, "_MANAGER", mine)                                       # um gerenciador do processo conhecido
    try:
        before = guard.qt_look()
        assert guard.look_changes(before, guard.qt_look()) == []
        LEAKS[what]()
        assert what in guard.look_changes(before, guard.qt_look())
        guard.restore_look(before)
        assert guard.look_changes(before, guard.qt_look()) == []
        assert Q._MANAGER is mine and mine.current.key == C.DEFAULT
    finally:
        mine.close()


def test_the_process_manager_being_born_in_the_default_theme_is_not_a_leak_but_in_another_theme_is(monkeypatch):
    monkeypatch.setattr(Q, "_MANAGER", None)
    before = guard.qt_look()
    born = Q.manager()                                                             # o que a primeira janela do app faz
    try:
        assert guard.look_changes(before, guard.qt_look()) == []
        born.apply(OTHER)
        assert "tema" in guard.look_changes(before, guard.qt_look())
        guard.restore_look(before)
        assert Q._MANAGER is None and guard.look_changes(before, guard.qt_look()) == []
    finally:
        born.close()


def test_the_hook_fails_the_test_that_leaked_and_lets_a_clean_one_through():
    item = types.SimpleNamespace(stash=pytest.Stash())
    setup = guard.pytest_runtest_setup(item)
    next(setup)                                                                    # a foto de antes, antes de qualquer fixture
    with pytest.raises(StopIteration):
        setup.send(None)
    clean = guard.pytest_runtest_teardown(item)
    next(clean)
    with pytest.raises(StopIteration) as done:
        clean.send("resultado do teste")
    assert done.value.value == "resultado do teste"                                # teste limpo: a guarda não muda nada
    _leave_font()                                                                  # o teste "esquece" de devolver a fonte
    leaked = guard.pytest_runtest_teardown(item)
    next(leaked)
    with pytest.raises(AssertionError, match="fonte"):
        leaked.send("resultado do teste")
    assert guard.look_changes(item.stash[guard._LOOK], guard.qt_look()) == []      # e o teste seguinte recebe o visual de volta
    _leave_palette()                                                               # o teardown de um fixture falha E o visual ficou mudado
    broken = guard.pytest_runtest_teardown(item)
    next(broken)
    with pytest.raises(ZeroDivisionError):                                         # o erro de quem falhou não é trocado pelo da guarda
        broken.throw(ZeroDivisionError("teardown de um fixture"))
    assert guard.look_changes(item.stash[guard._LOOK], guard.qt_look()) == []


def test_every_test_of_the_suite_runs_inside_the_guards(request):
    assert "no_window_outlives_its_test" in request.fixturenames                   # autouse: vale sem ninguém pedir
    hooks = request.config.pluginmanager.hook
    for name in ("pytest_runtest_setup", "pytest_runtest_teardown"):
        impls = [impl for impl in getattr(hooks, name).get_hookimpls() if impl.function is getattr(guard, name)]
        assert impls and all(impl.wrapper and impl.tryfirst for impl in impls), name   # por fora de todos os fixtures


def test_a_window_born_in_a_test_dies_with_it_and_takes_its_timers_along():
    before = QWidget()                                                             # já existia: não é de quem entra depois
    try:
        with guard.returning_windows():
            mine = QWidget()
            timer = QTimer(mine)
            timer.start(500)
            mine.show()
            owned = QWidget(before, Qt.WindowType.Window)                          # janela com dono: morre com o dono
            assert shiboken6.getCppPointer(mine)[0] in guard.own_windows(_APP)
            assert shiboken6.getCppPointer(owned)[0] not in guard.own_windows(_APP)
        assert not shiboken6.isValid(mine) and not shiboken6.isValid(timer)
        assert shiboken6.isValid(before) and shiboken6.isValid(owned)
    finally:
        before.deleteLater()


def test_a_bar_built_by_a_test_does_not_stay_alive_under_the_next_ones(tmp_path):
    from agent_bar import settings as cfg
    from agent_bar import window as W
    from agent_bar.core import AppCore
    with guard.returning_windows():
        settings = cfg.Settings()
        bar = W.Bar(settings, core=AppCore(settings, tray_available=lambda: False))
        bar.worker.stop()
        timers = [t for t in bar.findChildren(QTimer) if t.isActive()]
        assert timers, "a barra não liga mais cronômetro nenhum ao nascer: este teste precisa de outro exemplo"
        windows = [w for w in _APP.topLevelWidgets() if w.parent() is None and shiboken6.isValid(w)]
        assert bar in windows and bar.details in windows
    assert not shiboken6.isValid(bar) and not shiboken6.isValid(bar.details)
    assert not any(shiboken6.isValid(t) for t in timers)
