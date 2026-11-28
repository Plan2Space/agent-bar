"""A vista "Medidas": a planta com cotas internas desenhada em Qt, rótulos sem sobreposição."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_bar.cockpit import plan_dims as D  # noqa: E402

_APP = QApplication.instance() or QApplication([])
L_SHAPE = [(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (1.2, 1.0), (1.2, 1.2), (1.0, 1.2), (1.0, 3.0), (0.0, 3.0)]


def _plan(crowded: bool = False) -> D.Plan:
    plan = D.Plan(L_SHAPE, 6.92, [D.Opening("o00", "door", (0.0, 1.6), (0.0, 2.4), 0.8),
                                  D.Opening("o01", "window", (1.8, 0.0), (3.4, 0.0), 1.6)],
                  [D.Furniture("Cama", 0.1, 1.3, 0.85, 1.6)])
    if crowded:                                                                  # muitos rótulos no mesmo canto
        plan.furniture += [D.Furniture("Criado-mudo", 0.1, 2.5, 0.4, 0.4), D.Furniture("Banco", 0.1, 1.2, 0.8, 0.3),
                           D.Furniture("Guarda-roupa", 2.0, 0.1, 1.5, 0.6)]
    return plan


@pytest.mark.parametrize("crowded", [False, True])
def test_no_two_labels_overlap(crowded):
    font = QFont()
    font.setPointSize(9)
    font.setBold(True)
    from agent_bar.cockpit.ui.plan_render import label_boxes
    boxes = [b for b, _t, _c in label_boxes(
        _plan(crowded), QSize(900, 700), font)]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not a.intersects(b), (a, b)


def test_the_drawing_has_every_dimension_label_once():
    from agent_bar.cockpit.ui.plan_render import label_boxes, render
    img = render(_plan(), QSize(900, 700))
    assert not img.isNull() and img.size() == QSize(900, 700)
    texts = [t for _b, t, _c in label_boxes(_plan(), QSize(900, 700), QFont())]
    assert texts.count("4,00 m (400 cm)") == 1 and "Largura total interna 4,00 m (400 cm)" in texts
    assert "Porta · 0,80 m (80 cm)" in texts and any(t.startswith("Cama 0,85 × 1,60 m") for t in texts)
    assert not any(t.startswith("0,20 m") for t in texts)                       # aresta curta: sem cota


def test_the_sheet_colors_read_on_white_paper():
    """A folha "Medidas" não segue o tema (é um desenho em papel); as cores de texto passam 4,5:1 no papel branco."""
    from agent_bar.cockpit.ui.theme import drawing as SHEET
    from agent_bar.cockpit.ui.theme.tokens import contrast
    low = {k: round(contrast(v, SHEET.PAPER), 2) for k, v in SHEET.TEXT_ON_PAPER.items() if contrast(v, SHEET.PAPER) < 4.5}
    assert low == {}
