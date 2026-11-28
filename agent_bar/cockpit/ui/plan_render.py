"""plan_render.py — desenha a planta com cotas internas (plan_dims) num QImage, com QPainter. Somente leitura.

Rótulos nunca se sobrepõem: todos viram caixas na tela e `plan_dims.spread` afasta quem colide (cada um para o lado
de dentro da sua cota). Rótulo com fundo, para ler sobre a parede ou o móvel.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF

from agent_bar.cockpit import plan_dims as D
from agent_bar.cockpit.ui.theme import drawing as SHEET

INK, DIM, DOOR, WINDOW = QColor(SHEET.INK), QColor(SHEET.DIM), QColor(SHEET.DOOR), QColor(SHEET.WINDOW)
FLOOR, FURN, FURN_EDGE, PAPER = (QColor(SHEET.FLOOR), QColor(*SHEET.FURN_FILL), QColor(SHEET.FURN_EDGE),
                                 QColor(SHEET.PAPER))   # a folha técnica não segue o tema (theme/drawing.py)
PAD_PX = 70


class _View:
    """Metros -> pixels (y para cima no papel, para baixo na tela), com margem para as cotas totais."""

    def __init__(self, plan: D.Plan, size: QSize) -> None:
        xs = [p[0] for p in plan.polygon]
        ys = [p[1] for p in plan.polygon]
        self.x0, self.x1 = min(xs) - 0.4, max(xs) + 1.2
        self.y0, self.y1 = min(ys) - 0.5, max(ys) + 0.9
        w, h = size.width() - 2 * PAD_PX, size.height() - 2 * PAD_PX - 30
        self.k = min(w / (self.x1 - self.x0), h / (self.y1 - self.y0))
        self.ox = PAD_PX + (w - self.k * (self.x1 - self.x0)) / 2
        self.oy = PAD_PX + 30 + (h - self.k * (self.y1 - self.y0)) / 2

    def pt(self, p: tuple[float, float]) -> QPointF:
        return QPointF(self.ox + (p[0] - self.x0) * self.k, self.oy + (self.y1 - p[1]) * self.k)


def label_boxes(plan: D.Plan, size: QSize, font: QFont) -> list[tuple[D.Box, str, QColor]]:
    """As caixas dos rótulos na tela, já afastadas (nenhuma se sobrepõe). Usada pelo desenho e pelo teste."""
    v = _View(plan, size)
    fm = QFontMetricsF(font)
    wanted: list[tuple[D.Box, str, QColor]] = []

    def box(center: QPointF, text: str, away: tuple[float, float], color: QColor) -> None:
        w, h = fm.horizontalAdvance(text) + 8, fm.height() + 4
        wanted.append((D.Box(center.x() - w / 2, center.y() - h / 2, w, h, away), text, color))

    for d in [*D.overall(plan.polygon), *D.edge_dims(plan.polygon)]:
        mid = v.pt(((d.a[0] + d.b[0]) / 2, (d.a[1] + d.b[1]) / 2))
        away = (d.normal[0], -d.normal[1])                                    # normal do papel -> tela (y invertido)
        box(QPointF(mid.x() + away[0] * 14, mid.y() + away[1] * 14), d.text, away, DIM if "total" not in d.text else INK)
    for o in plan.openings:
        mid = v.pt(((o.a[0] + o.b[0]) / 2, (o.a[1] + o.b[1]) / 2))
        box(QPointF(mid.x(), mid.y() + 18), o.text, (0.0, 1.0), DOOR if o.kind == "door" else WINDOW)
    for f in plan.furniture:
        box(v.pt((f.x0 + f.w / 2, f.y0 + f.h / 2)), f.text, (0.0, 1.0), FURN_EDGE)
    placed = D.spread([b for b, _t, _c in wanted])
    return [(p, t, c) for p, (_b, t, c) in zip(placed, wanted)]


def _arrow(p: QPainter, a: QPointF, b: QPointF) -> None:
    p.drawLine(a, b)
    for tip, tail in ((a, b), (b, a)):
        dx, dy = tail.x() - tip.x(), tail.y() - tip.y()
        n = max((dx * dx + dy * dy) ** 0.5, 1e-6)
        ux, uy = dx / n, dy / n
        p.drawPolygon(QPolygonF([tip, QPointF(tip.x() + ux * 9 - uy * 4, tip.y() + uy * 9 + ux * 4),
                                 QPointF(tip.x() + ux * 9 + uy * 4, tip.y() + uy * 9 - ux * 4)]))


def render(plan: D.Plan, size: QSize, title: str = "") -> QImage:
    img = QImage(size, QImage.Format.Format_ARGB32)
    img.fill(PAPER)
    v = _View(plan, size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont(p.font())
    font.setPointSize(9)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QPen(INK, 5))
    p.setBrush(FLOOR)
    p.drawPolygon(QPolygonF([v.pt(q) for q in plan.polygon]))
    p.setPen(QPen(FURN_EDGE, 1))
    p.setBrush(FURN)
    for f in plan.furniture:
        p.drawRect(QRectF(v.pt((f.x0, f.y0 + f.h)), v.pt((f.x0 + f.w, f.y0))))
    for o in plan.openings:
        p.setPen(QPen(DOOR if o.kind == "door" else WINDOW, 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawLine(v.pt(o.a), v.pt(o.b))
    for d in [*D.overall(plan.polygon), *D.edge_dims(plan.polygon)]:
        color = INK if "total" in d.text else DIM
        p.setPen(QPen(color, 1.4))
        p.setBrush(color)
        _arrow(p, v.pt(d.a), v.pt(d.b))
    for b, text, color in label_boxes(plan, size, font):                     # rótulos por cima de tudo, sem sobrepor
        r = QRectF(b.x, b.y, b.w, b.h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 215))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(color)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    head = QFont(font)
    head.setPointSize(11)
    p.setFont(head)
    p.setPen(INK)
    p.drawText(QRectF(10, 8, size.width() - 20, 26), Qt.AlignmentFlag.AlignLeft,
               title or f"Medidas internas medidas no SketchUp reaberto · área {D.br(plan.area)} m²")
    p.end()
    return img


__all__ = ["label_boxes", "render"]
