"""bar_widgets.py — peças da barra como na referência do dono: cubo da marca, recursos empilhados com ícone e o
workflow em destaque (nome, barra de progresso medida e etapa). Só desenho: os valores chegam prontos."""
from __future__ import annotations

import datetime as dt
import html
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from agent_bar.activity import SPINNING
from agent_bar.cockpit.ui.mission import effective_state, glyph_icon, hidpi_pixmap
from agent_bar.trace_view import live_render

TONE_RGB = {"normal": (189, 189, 196), "ok": (61, 220, 132), "attention": (240, 180, 80)}
ROWS_PER_COLUMN = 5                                   # CPU, GPU, VRAM, RAM, Locks; o resto (disco, filas) vai para a 2ª coluna
STEP_MAX = 30                                         # a etapa longa é encurtada com "…"; o texto inteiro fica na dica


def brand_cube(px: int, dpr: float = 1.0) -> QPixmap:
    """Cubo isométrico da marca, vetorial: três faces dentro de um contorno hexagonal (sem arquivo de imagem)."""
    pm = QPixmap(round(px * dpr), round(px * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = px / 2

    def hexagon(r: float) -> list[QPointF]:           # topo, alto-direita, baixo-direita, base, baixo-esquerda, alto-esquerda
        dx = r * 0.866
        return [QPointF(c, c - r), QPointF(c + dx, c - r / 2), QPointF(c + dx, c + r / 2), QPointF(c, c + r),
                QPointF(c - dx, c + r / 2), QPointF(c - dx, c - r / 2)]

    teal, violet, light = QColor(94, 234, 212), QColor(139, 92, 246), QColor(236, 240, 255)
    ring = QLinearGradient(0, 0, px, px)
    ring.setColorAt(0.0, teal)
    ring.setColorAt(1.0, violet)
    p.setPen(QPen(QBrush(ring), max(1.5, px * 0.09), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.drawPolygon(QPolygonF(hexagon(px * 0.44)))
    top, top_r, low_r, base, low_l, top_l = hexagon(px * 0.24)
    mid = QPointF(c, c)
    p.setPen(Qt.PenStyle.NoPen)
    for color, face in ((light, [top, top_r, mid, top_l]), (teal, [top_l, mid, base, low_l]), (violet, [mid, top_r, low_r, base])):
        p.setBrush(color)
        p.drawPolygon(QPolygonF(face))
    p.end()
    return pm


def _label(css: str) -> QLabel:
    lb = QLabel()
    lb.setTextFormat(Qt.TextFormat.PlainText)           # texto de arquivo: nunca rich text
    lb.setStyleSheet(css)
    return lb


class ResourceStack(QWidget):
    """Recursos empilhados, um por linha, com ícone. `text()` devolve a mesma leitura numa linha só."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(5)
        self._grid.setVerticalSpacing(0)
        self._cells: list[tuple[QLabel, QLabel, QLabel]] = []
        self._count = 0
        self._short = False
        self._text = ""

    def set_model(self, model) -> None:
        self._text = model.text
        self._count = len(model.rows)
        while len(self._cells) < self._count:
            i = len(self._cells)
            cell = (QLabel(), _label(""), _label(""))
            column = i // ROWS_PER_COLUMN
            for j, w in enumerate(cell):
                w.setParent(self)
                self._grid.addWidget(w, i % ROWS_PER_COLUMN, column * 3 + j)
            self._cells.append(cell)
        for row, (icon, name, value) in zip(model.rows, self._cells):
            rgb = TONE_RGB.get(row.tone, TONE_RGB["normal"])
            css = f"color: rgb{rgb}; font-size: 10px;"
            icon.setPixmap(hidpi_pixmap(glyph_icon(row.key, rgb, 11), 11))
            name.setStyleSheet(css)
            value.setStyleSheet(css)
            name.setText(row.name)
            value.setText(row.value)
        self._apply_rows()

    def set_short(self, on: bool) -> None:
        """Monitor estreito: só a primeira coluna (disco e filas continuam na dica)."""
        if on != self._short:
            self._short = on
            self._apply_rows()

    def hidden_names(self) -> list[str]:
        """Linhas que a versão curta deixou de fora."""
        return [name.text() for _icon, name, _value in self._cells[ROWS_PER_COLUMN:self._count]] if self._short else []

    def _apply_rows(self) -> None:
        shown = min(self._count, ROWS_PER_COLUMN) if self._short else self._count
        for i, cell in enumerate(self._cells):
            for w in cell:
                w.setVisible(i < shown)
        self._grid.invalidate()
        self.updateGeometry()

    def text(self) -> str:
        return self._text


@dataclass(frozen=True)
class Featured:
    title: str
    step: str
    fraction: float | None                             # None = sem total medido: nenhuma barra
    tooltip: str


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= STEP_MAX else text[:STEP_MAX - 1].rstrip() + "…"


def featured_workflow(runs, sessions, now: dt.datetime) -> Featured | None:
    """O workflow em destaque: o render com span vivo; sem ele, a primeira sessão em execução COM progresso medido."""
    live = live_render(runs, now)
    if live is not None:
        step = f"câmera {live.camera}" if live.camera else ""
        fraction = live.done / live.total if live.total else None
        tip = "\n".join(x for x in (f"Execução {live.run_id}" if live.run_id else "", live.title, step) if x)
        return Featured(live.title, _short(step), fraction, tip)
    for v in sessions or ():
        p = v.progress
        if p is None or p.fraction is None or effective_state(v) not in SPINNING:
            continue
        step = v.stage or v.task or ""
        tip = "\n".join(x for x in (v.name, p.text, step) if x)
        return Featured(f"{_short(v.name)} {round(p.fraction * 100)}%", _short(step), p.fraction, tip)
    return None


class _Meter(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.fraction = 0.0
        self.setFixedHeight(5)
        self.setMinimumWidth(110)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 2.5, 2.5)
        p.setBrush(QColor(*TONE_RGB["ok"]))
        p.drawRoundedRect(QRectF(0, 0, self.width() * self.fraction, self.height()), 2.5, 2.5)
        p.end()


class WorkflowBlock(QWidget):
    """Workflow em destaque: nome, barra de progresso e etapa. `text()` é o título."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._short = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        self.title = _label("color: rgb(240,240,240); font-size: 12px; font-weight: 600;")
        self.meter = _Meter()
        self.step = _label("color: rgb(189,189,196); font-size: 10px; font-style: italic;")
        v.addStretch()
        v.addWidget(self.title)
        v.addWidget(self.meter)
        v.addWidget(self.step)
        v.addStretch()

    def show_model(self, f: Featured | None) -> None:
        self.title.setText("" if f is None else f.title)
        self.step.setText("" if f is None else f.step)
        self.step.setVisible(bool(f and f.step) and not self._short)
        self.meter.setVisible(bool(f) and f.fraction is not None)
        self.meter.fraction = 0.0 if f is None or f.fraction is None else min(max(f.fraction, 0.0), 1.0)
        self.meter.update()
        # nome, etapa e execução vêm de arquivo: sem escapar, o Qt os leria como HTML
        self.setToolTip("" if f is None else "<qt>" + html.escape(f.tooltip).replace("\n", "<br>") + "</qt>")
        self.updateGeometry()

    def set_short(self, on: bool) -> None:
        """Monitor estreito: título e barra; a etapa fica na dica."""
        if on == self._short:
            return
        self._short = on
        self.step.setVisible(bool(self.step.text()) and not on)
        self.meter.setMinimumWidth(64 if on else 110)
        self.updateGeometry()

    def text(self) -> str:
        return self.title.text()
