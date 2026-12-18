"""Plantado pela revisão cruzada (não faz parte do PR): mede o que os testes de largura medem, por fonte."""
from PySide6.QtGui import QFontInfo
from tests.test_agent_bar import gui, snap  # noqa: F401


def test_measure(screen_font, gui, capsys):  # noqa: F811
    from agent_bar import geometry as geo
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    lab = bar.human_badge
    with capsys.disabled():
        print(f"\nXREVIEW {screen_font}: app={QFontInfo(app.font()).family()} badge={QFontInfo(lab.font()).family()} "
              f"{lab.font().pointSizeF()}pt natural={bar.width()} hint={bar.layout().sizeHint().width()} MIN={geo.MIN_BAR_W}")
