"""Plantado pela revisão cruzada (não faz parte do PR): regressões de propósito para ver se as guardas pegam."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

_APP = QApplication.instance() or QApplication([])
_KEEP: dict = {}


def test_p01_record_baseline():
    _KEEP["font"] = QFont(_APP.font())
    _KEEP["palette"] = QPalette(_APP.palette())
    _KEEP["sheet"] = _APP.styleSheet()


def test_p02_leaves_font():                      # esperado: ERROR no teardown
    f = QFont(_APP.font())
    f.setPointSize(f.pointSize() + 5)
    _APP.setFont(f)


def test_p03_font_is_back():                     # esperado: passa
    assert _APP.font() == _KEEP["font"]


def test_p04_leaves_palette_and_sheet():         # esperado: ERROR no teardown
    p = QPalette(_APP.palette())
    p.setColor(QPalette.ColorRole.Window, QColor("#abcdef"))
    _APP.setPalette(p)
    _APP.setStyleSheet("QLabel{color:#abcdef}")


def test_p05_palette_and_sheet_are_back():       # esperado: passa
    assert _APP.palette() == _KEEP["palette"] and _APP.styleSheet() == _KEEP["sheet"]


def test_p06_leaves_theme():                     # esperado: ERROR no teardown
    from agent_bar.cockpit.ui.theme import catalog as C
    from agent_bar.cockpit.ui.theme import qt as Q
    Q.manager().apply(next(t for t in C.THEMES if t.key != C.DEFAULT))


def test_p07_theme_is_back():                    # esperado: passa
    from agent_bar.cockpit.ui.theme import catalog as C
    from agent_bar.cockpit.ui.theme import qt as Q
    assert Q._MANAGER is None or Q._MANAGER.current.key == C.DEFAULT
    assert _APP.font() == _KEEP["font"] and _APP.palette() == _KEEP["palette"]


def test_p08_leaves_window_with_timer():         # esperado: passa (a guarda das janelas destrói, não reprova)
    w = QWidget()
    t = QTimer(w)
    t.start(50)
    w.show()
    _KEEP["w"], _KEEP["t"] = w, t


def test_p09_window_is_gone():                   # esperado: passa
    assert not shiboken6.isValid(_KEEP["w"]) and not shiboken6.isValid(_KEEP["t"])


def test_p10_class_font_leak():                  # a guarda NÃO promete ver fonte por classe: documenta o limite
    f = QFont(_APP.font())
    f.setPointSize(f.pointSize() + 9)
    QApplication.setFont(f, "QLabel")
    _KEEP["classfont"] = f


def test_p11_class_font_still_leaked():
    from PySide6.QtWidgets import QLabel
    leaked = QLabel("x").font().pointSize() == _KEEP["classfont"].pointSize()
    QApplication.setFont(_KEEP["font"], "QLabel")        # devolve à mão
    assert not leaked, "fonte por classe (QApplication.setFont(f, 'QLabel')) vaza sem a guarda ver"
