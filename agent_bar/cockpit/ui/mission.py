"""mission.py — componentes do Mission Control (P2S-AGENT-BAR-MISSION-CONTROL-002 §3, MC-01a).

Entram no DS-R3 da P2S-STUDIO-DESIGN-SYSTEM-001: cada um pinta só com PAPÉIS do tema ativo (nunca hex), declara os
estados e tem o "modelo" (texto, fração, papel de cor) separado da pintura para ser testado sem tela.

Regras herdadas:
- OBS-R2 / MC-R14: sem unidade mensurável não há percentual; a barra vira indeterminada.
- OBS-R3 / MC-R18: amostra vencida = STALE (com a idade); ausente = UNKNOWN.
- Estado nunca só por cor: todo indicador tem palavra.

Este módulo traz ActivityRing, StatusIndicator, ResourceMeter, WorkflowProgress, LockIndicator (MC-01a) e AgentIcon,
SessionChip, SessionCard e ExecutorChip (MC-01b). O TraceWaterfall vem com o MC-11, quando existir o modelo de spans.
"""
from __future__ import annotations

import math
import os
import weakref
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from agent_bar.activity import LABEL, SPINNING, WAITING, Activity, elapsed_text
from agent_bar.cockpit.ui.theme import catalog as _catalog
from agent_bar.cockpit.ui.theme.legacy import EXEMPT
from agent_bar.cockpit.ui.theme.qt import manager

# ------------------------------------------------------------------------------------------------ tema vivo
_LIVE: "weakref.WeakSet[QWidget]" = weakref.WeakSet()
_HOOKED_ON: "weakref.WeakSet" = weakref.WeakSet()                              # gerenciadores que já têm o gancho


def _repaint_all(_theme) -> None:
    for w in list(_LIVE):
        try:
            hook = getattr(w, "on_theme", None)
            if hook is not None:
                hook()
            w.update()
        except RuntimeError:                                                  # objeto C++ já destruído: segue os outros
            _LIVE.discard(w)


def _themed(widget: QWidget) -> None:
    """Registra o widget para repintar quando o tema mudar (sem guardar referência forte)."""
    _LIVE.add(widget)
    mgr = manager()
    if mgr not in _HOOKED_ON:
        mgr.on_change(_repaint_all)
        _HOOKED_ON.add(mgr)


def _color(role: str) -> QColor:
    return QColor(manager().current.color(role))


def _c(widget: QWidget, role: str) -> QColor:
    """Cor do papel para ESTE widget: numa janela isenta de tema (barra e painel flutuantes, fundo escuro fixo como na
    referência) vale sempre a paleta escura padrão; nas demais, o tema atual. Tema claro nunca pinta texto escuro no painel escuro."""
    if widget.window().property(EXEMPT):
        return QColor(_catalog.get(_catalog.DEFAULT).color(role))
    return _color(role)


def _luminance(c: QColor) -> float:
    f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * f(c.redF()) + 0.7152 * f(c.greenF()) + 0.0722 * f(c.blueF())


def _badge_colors(bg: QColor) -> tuple[QColor, str]:
    """(fundo, texto) do selo: texto branco ou quase-preto (o de maior contraste WCAG); se ainda ficar abaixo de 4,5:1,
    o fundo é escurecido/clareado em passos até passar (luminosidade HSL não mede contraste)."""
    dark = QColor(20, 20, 24)
    for _ in range(12):
        lb = _luminance(bg)
        white, black = (1.0 + 0.05) / (lb + 0.05), (lb + 0.05) / (_luminance(dark) + 0.05)
        if max(white, black) >= 4.5:
            return bg, "rgb(255,255,255)" if white >= black else "rgb(20,20,24)"
        bg = bg.darker(108) if white >= black else bg.lighter(108)
    return bg, "rgb(255,255,255)" if white >= black else "rgb(20,20,24)"


# ------------------------------------------------------------------------------------------------ StatusIndicator
STATUS_ROLE = {
    Activity.IDLE: "text_muted", Activity.RUNNING: "success", Activity.BACKGROUND_RUNNING: "info",
    Activity.WAITING_RESOURCE: "warning", Activity.WAITING_DEPENDENCY: "warning", Activity.RATE_LIMITED: "warning",
    Activity.FAILED: "danger", Activity.UNKNOWN: "text_muted", Activity.STALE: "text_muted",
}


def status_model(state: Activity) -> tuple[str, str]:
    """(palavra em maiúsculas, papel de cor). A palavra carrega o estado; a cor só reforça."""
    return LABEL[state].upper(), STATUS_ROLE[state]


class StatusIndicator(QWidget):
    """Pílula com ponto + palavra ("● EXECUTANDO")."""

    def __init__(self, state: Activity = Activity.UNKNOWN, parent: QWidget | None = None):
        super().__init__(parent)
        self.state = state
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        _themed(self)
        self._resize()

    def set_state(self, state: Activity) -> None:
        if state != self.state:
            self.state = state
            self._resize()
            self.update()

    def pill(self) -> tuple[str, str]:
        """(palavra, papel) desenhados; subclasses trocam só isto."""
        return status_model(self.state)

    def text(self) -> str:
        return self.pill()[0]

    def _resize(self) -> None:
        fm = self.fontMetrics()
        self.setFixedSize(fm.horizontalAdvance(self.text()) + 30, fm.height() + 8)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        word, role = self.pill()
        c = _c(self, role)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(c, 1))
        fill = QColor(c)
        fill.setAlpha(36)
        p.setBrush(fill)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        d = 6
        p.drawEllipse(QRectF(10, (r.height() - d) / 2 + 0.5, d, d))
        p.setPen(c)
        p.drawText(QRectF(22, 0, r.width() - 22, r.height()), Qt.AlignmentFlag.AlignVCenter, word)
        p.end()


# ------------------------------------------------------------------------------------------------ ActivityRing
class RingMode(Enum):
    STOPPED = "parado"
    SPINNING = "girando"
    WAITING = "espera"
    STALE = "vencido"


def ring_mode(state: Activity) -> RingMode:
    if state in SPINNING:
        return RingMode.SPINNING
    if state in WAITING:
        return RingMode.WAITING
    if state in (Activity.STALE, Activity.UNKNOWN):
        return RingMode.STALE
    return RingMode.STOPPED


class ActivityRing(QWidget):
    """Anel de atividade: gira só em execução comprovada (MC-R02); pontilhado na espera; tracejado quando vencido.

    O timer da animação só existe enquanto gira (MC-R24)."""

    STEP_MS = 50

    def __init__(self, size: int = 28, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.state = Activity.IDLE
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.setInterval(self.STEP_MS)
        self.timer.timeout.connect(self._step)
        _themed(self)

    @property
    def mode(self) -> RingMode:
        return ring_mode(self.state)

    def set_state(self, state: Activity) -> None:
        self.state = state
        self._sync_timer()
        self.setToolTip(LABEL[state])
        self.update()

    def _sync_timer(self) -> None:
        """Anima só girando E visível (MC-R24)."""
        if self.mode is RingMode.SPINNING and self.isVisible():
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def showEvent(self, e) -> None:  # noqa: N802 (Qt)
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e) -> None:  # noqa: N802 (Qt)
        super().hideEvent(e)
        self._sync_timer()

    def _step(self) -> None:
        self.angle = (self.angle + 12) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        mode = self.mode
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(2.0, self.width() / 10)
        r = QRectF(self.rect()).adjusted(w, w, -w, -w)
        track = _c(self, "border")
        p.setPen(QPen(track, w))
        p.drawEllipse(r)
        if mode is RingMode.SPINNING:
            p.setPen(QPen(_c(self, "success"), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(r, int(-self.angle * 16), 100 * 16)
        elif mode is RingMode.WAITING:
            p.setPen(QPen(_c(self, "warning"), w, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(r)
        elif mode is RingMode.STALE:
            p.setPen(QPen(_c(self, "text_muted"), w, Qt.PenStyle.DashLine))
            p.drawEllipse(r)
        p.end()


# ------------------------------------------------------------------------------------------------ ResourceMeter
@dataclass(frozen=True)
class MeterModel:
    text: str                 # "9,4 / 16 GB (59%)", "28%", "telemetria vencida (12s)", "desconhecido"
    fraction: float | None    # 0..1, ou None quando não há medida confiável
    role: str                 # papel de cor da barra


def _num(v: float) -> str:
    return f"{v:.1f}".replace(".", ",") if v % 1 else f"{v:.0f}"


def meter_model(value: float | None, limit: float | None = None, unit: str = "%", age_s: float | None = None,
                stale_s: float = 6.0, warn: float = 0.75, danger: float = 0.9) -> MeterModel:
    """`value` em `unit`; com `limit` vira fração value/limit, sem `limit` só vale para `%`. `stale_s` = GPU-R03."""
    if value is None or not math.isfinite(value) or (limit is not None and not math.isfinite(limit)):
        return MeterModel("desconhecido", None, "text_muted")
    if limit is not None and limit <= 0:
        limit = None                                                          # limite inválido = sem limite
    if age_s is not None and age_s > stale_s:
        return MeterModel(f"telemetria vencida ({elapsed_text(age_s)})", None, "text_muted")
    if limit:
        frac = min(max(value / limit, 0.0), 1.0)
        text = f"{_num(value)} / {_num(limit)} {unit} ({round(frac * 100)}%)"
    elif unit == "%":
        frac = min(max(value / 100.0, 0.0), 1.0)
        text = f"{round(value)}%"
    else:
        return MeterModel(f"{_num(value)} {unit}", None, "info")       # sem limite não há fração honesta
    role = "danger" if frac >= danger else "warning" if frac >= warn else "success"
    return MeterModel(text, frac, role)


def _draw_meter_icon(p: QPainter, r: QRectF, kind: str, color) -> None:
    """Glifos de 12 px desenhados com formas (CPU = chip, RAM = pente, disco = cilindro, GPU = placa, VRAM = chip)."""
    p.save()
    pen = QPen(color)
    pen.setWidthF(1.2)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    if kind == "cpu":
        p.drawRect(QRectF(x + 2.5, y + 2.5, w - 5, h - 5))
        for i in (4.0, 8.0):
            p.drawLine(QPointF(x + i, y), QPointF(x + i, y + 2.5))
            p.drawLine(QPointF(x + i, y + h - 2.5), QPointF(x + i, y + h))
    elif kind in ("ram", "vram"):
        p.drawRect(QRectF(x, y + 3, w, h - 6))
        for i in (3.0, 6.0, 9.0):
            p.drawLine(QPointF(x + i, y + 3), QPointF(x + i, y + h - 3))
    elif kind == "disk":
        p.drawEllipse(QRectF(x + 1, y + 1, w - 2, 4))
        p.drawLine(QPointF(x + 1, y + 3), QPointF(x + 1, y + h - 3))
        p.drawLine(QPointF(x + w - 1, y + 3), QPointF(x + w - 1, y + h - 3))
        p.drawArc(QRectF(x + 1, y + h - 5, w - 2, 4), 180 * 16, 180 * 16)
    elif kind == "gpu":
        p.drawRect(QRectF(x, y + 2, w, h - 5))
        p.drawEllipse(QRectF(x + 3, y + 4, 5, 5))
        p.drawLine(QPointF(x + 1, y + h - 1), QPointF(x + w - 1, y + h - 1))
    elif kind == "lock":                                                      # cadeado: arco + corpo
        x, y, w, h = r.x(), r.y(), r.width(), r.height()
        p.drawArc(QRectF(x + w * 0.25, y, w * 0.5, h * 0.75), 0, 180 * 16)
        p.drawRoundedRect(QRectF(x + w * 0.1, y + h * 0.4, w * 0.8, h * 0.6), 1.5, 1.5)
    elif kind == "agents":                                                    # pessoa: cabeca + ombros
        p.drawEllipse(QRectF(x + w * 0.32, y + 1, w * 0.36, h * 0.36))
        p.drawArc(QRectF(x + w * 0.12, y + h * 0.5, w * 0.76, h * 0.9), 0, 180 * 16)
    elif kind == "usage":                                                     # barras de grafico
        for i, frac in enumerate((0.45, 0.8, 0.6)):
            bx = x + 1.5 + i * (w - 3) / 3
            p.drawLine(QPointF(bx + 1, y + h - 1), QPointF(bx + 1, y + h - 1 - (h - 2) * frac))
    elif kind == "check":                                                     # circulo com visto
        p.drawEllipse(QRectF(x + 0.5, y + 0.5, w - 1, h - 1))
        p.drawPolyline([QPointF(x + w * 0.28, y + h * 0.52), QPointF(x + w * 0.44, y + h * 0.68), QPointF(x + w * 0.74, y + h * 0.34)])
    elif kind == "branch":                                                    # dois nos ligados (repositorio)
        p.drawEllipse(QRectF(x + 1, y + 1, 3.5, 3.5))
        p.drawEllipse(QRectF(x + w - 4.5, y + h - 4.5, 3.5, 3.5))
        p.drawLine(QPointF(x + 2.75, y + 4.5), QPointF(x + 2.75, y + h * 0.55))
        p.drawLine(QPointF(x + 2.75, y + h * 0.55), QPointF(x + w - 2.75, y + h * 0.55))
        p.drawLine(QPointF(x + w - 2.75, y + h * 0.55), QPointF(x + w - 2.75, y + h - 4.5))
    elif kind == "copy":                                                      # duas folhas
        p.drawRect(QRectF(x + 3.5, y + 0.5, w - 4.5, h - 4.5))
        p.drawPolyline([QPointF(x + 3.5, y + 3.5), QPointF(x + 0.5, y + 3.5), QPointF(x + 0.5, y + h - 0.5), QPointF(x + w - 4.5, y + h - 0.5), QPointF(x + w - 4.5, y + h - 4)])
    elif kind == "refresh":                                                   # arco quase fechado com ponta
        p.drawArc(QRectF(x + 1.5, y + 1.5, w - 3, h - 3), 40 * 16, 280 * 16)
        p.drawPolyline([QPointF(x + w - 2, y + 0.5), QPointF(x + w - 1.5, y + 3.8), QPointF(x + w - 4.8, y + 3.4)])
    elif kind == "pulse":                                                     # linha de pulso
        p.drawPolyline([QPointF(x, y + h * 0.55), QPointF(x + w * 0.28, y + h * 0.55), QPointF(x + w * 0.42, y + h * 0.1),
                        QPointF(x + w * 0.62, y + h * 0.95), QPointF(x + w * 0.76, y + h * 0.55), QPointF(x + w, y + h * 0.55)])
    elif kind == "layers":                                                    # pilha de losangos
        for dy in (0.0, 0.22):
            p.drawPolyline([QPointF(x, y + h * (0.4 + dy)), QPointF(x + w / 2, y + h * (0.15 + dy)), QPointF(x + w, y + h * (0.4 + dy)),
                            QPointF(x + w / 2, y + h * (0.65 + dy)), QPointF(x, y + h * (0.4 + dy))])
    p.restore()


HIDPI_SCALES = (1.0, 1.25, 1.5, 2.0, 3.0)


def hidpi_pixmap(icon: QIcon, px: int) -> QPixmap:
    """Pixmap do ícone na resolução física da tela (ícone de arquivo fica nítido em 125%+ de escala)."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QGuiApplication
    screen = QGuiApplication.primaryScreen()
    return icon.pixmap(QSize(px, px), screen.devicePixelRatio() if screen else 1.0)


def glyph_icon(kind: str, rgb: tuple[int, int, int] = (230, 230, 230), size: int = 16) -> QIcon:
    """Icone vetorial (mesmos glifos dos titulos) para botoes: sem fonte nem arquivo de imagem."""
    icon = QIcon()
    for dpr in HIDPI_SCALES:                                                     # uma imagem por escala: nítido em 125%/150%/200%/300%
        pm = QPixmap(round(size * dpr), round(size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        _draw_meter_icon(p, QRectF(2, 2, size - 4, size - 4), kind, QColor(*rgb))
        p.end()
        icon.addPixmap(pm)
    return icon


class TitleIcon(QWidget):
    """Glifo vetorial (sem fonte nem imagem) ao lado do titulo de um card; cor do papel `text_muted` do painel."""

    def __init__(self, kind: str, parent: QWidget, x: int = 0):
        super().__init__(parent)
        self.kind = kind
        self.x0 = x
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        parent.installEventFilter(self)                                       # recentra na vertical quando o titulo cresce
        self._center()
        self.show()

    def _center(self) -> None:
        self.move(self.x0, max(0, (self.parentWidget().height() - 16) // 2))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt)
        if event.type() == QEvent.Type.Resize and obj is self.parentWidget():
            self._center()
        return False

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        _draw_meter_icon(p, QRectF(2, 2, 12, 12), self.kind, _c(self, "text_muted"))
        p.end()


METER_MIN_BAR_W = 24.0     # a barra encolhe até aqui para o valor caber inteiro; abaixo disso o valor ganha reticências
METER_GAP = 6.0            # folga entre o valor e a barra


class ResourceMeter(QWidget):
    """Rótulo + valor + barra. A barra some (só trilho) quando a fração não é confiável.

    O valor nunca é cortado calado (MC-R21): a coluna do valor cresce até o texto caber e a barra encolhe; se nem assim
    couber, o texto sai com reticências e o tooltip guarda o valor inteiro."""

    def __init__(self, label: str, parent: QWidget | None = None, icon: str | None = None):
        super().__init__(parent)
        self.label = label
        self.icon = icon                                  # cpu | ram | disk | gpu | vram | None (glifo vetorial, sem fonte)
        self.model = meter_model(None)
        self.value_w = 0.0                                # coluna do valor combinada entre os medidores do mesmo card
        self.setMinimumSize(160, 18)
        _themed(self)

    def value_need(self) -> float:
        """Largura que o valor atual pede, já com a folga até a barra."""
        return self.fontMetrics().horizontalAdvance(self.model.text) + METER_GAP

    def layout_for(self, width: float | None = None) -> tuple[float, float, str]:
        """(largura do rótulo, largura da coluna do valor, texto exibido) para `width` (padrão: a largura atual).

        A coluna do valor é a maior entre a proporção antiga (52%), o que o texto pede e `value_w` (barras alinhadas
        no card), limitada para sobrar `METER_MIN_BAR_W` de barra. O texto exibido é o inteiro ou termina em "…"."""
        w = float(self.width() if width is None else width)
        fm = self.fontMetrics()
        icon_w = 18.0 if self.icon else 0.0
        label_w = icon_w + max(34.0, w * 0.14, fm.horizontalAdvance(self.label) + 8.0)
        need = self.value_need()
        text_w = max(0.0, min(max(w * 0.52, need, self.value_w), w - label_w - METER_MIN_BAR_W))
        text = self.model.text
        if need > text_w:
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(max(0.0, text_w - METER_GAP)))
        return label_w, text_w, text

    def set_value(self, value: float | None, limit: float | None = None, unit: str = "%",
                  age_s: float | None = None) -> None:
        self.model = meter_model(value, limit, unit, age_s)
        self.setToolTip(f"{self.label}: {self.model.text}")
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        icon_w = 18.0 if self.icon else 0.0
        label_w, text_w, text = self.layout_for()
        if self.icon:
            _draw_meter_icon(p, QRectF(0, h / 2 - 6, 12, 12), self.icon, _c(self, "text_muted"))
        p.setPen(_c(self, "text"))
        p.drawText(QRectF(icon_w, 0, label_w - icon_w, h), Qt.AlignmentFlag.AlignVCenter, self.label)
        p.setPen(_c(self, "text_muted") if self.model.fraction is None else _c(self, "text"))
        p.drawText(QRectF(label_w, 0, text_w - METER_GAP, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   text)
        bar = QRectF(label_w + text_w, h / 2 - 3, self.width() - label_w - text_w - 1, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(self, "surface_alt"))
        p.drawRoundedRect(bar, 3, 3)
        if self.model.fraction:
            p.setBrush(_c(self, self.model.role))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * self.model.fraction, bar.height()), 3, 3)
        p.end()


# ------------------------------------------------------------------------------------------------ WorkflowProgress
class StepState(Enum):
    DONE = "concluída"
    CURRENT = "atual"
    PENDING = "pendente"
    FAILED = "falha"


@dataclass(frozen=True)
class ProgressModel:
    fraction: float | None    # None = indeterminado
    text: str                 # "62% (5/8 câmeras)", "etapa 3 de 10: catálogo", "em andamento"


def progress_model(steps: list[tuple[str, StepState]] | None = None, current: float | None = None,
                   total: float | None = None, unit: str | None = None) -> ProgressModel:
    """Progresso só com medida: unidade explícita (`current/total/unit`) ou etapas DECLARADAS pelo produtor.

    Sem nenhum dos dois: indeterminado. Nunca inventa percentual (MC-R14, OBS-R2)."""
    if (current is not None and total and unit and math.isfinite(current) and math.isfinite(total)
            and total > 0):
        frac = min(max(current / total, 0.0), 1.0)
        return ProgressModel(frac, f"{round(frac * 100)}% ({_num(current)}/{_num(total)} {unit})")
    if steps:
        done = sum(1 for _, s in steps if s is StepState.DONE)
        fi = next((i for i, (_, s) in enumerate(steps) if s is StepState.FAILED), None)
        if fi is not None:
            return ProgressModel(done / len(steps), f"falha na etapa {fi + 1} de {len(steps)}: {steps[fi][0]}")
        if done == len(steps):
            return ProgressModel(1.0, f"{done} de {len(steps)} etapas concluídas")
        cur = next((name for name, s in steps if s is StepState.CURRENT), None)
        where = f": {cur}" if cur else ""
        return ProgressModel(done / len(steps), f"etapa {done + 1} de {len(steps)}{where}")
    return ProgressModel(None, "em andamento")


class WorkflowProgress(QWidget):
    """Barra de progresso genérica (MC-R13). Indeterminada = faixa deslizante, com timer só enquanto visível."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.model = progress_model()
        self.steps: list[tuple[str, StepState]] = []
        self.offset = 0.0
        self.animating = False
        self.stale = False
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._step)
        self.setMinimumSize(120, 8)
        self.setMaximumHeight(8)
        _themed(self)

    def set_progress(self, steps: list[tuple[str, StepState]] | None = None, current: float | None = None,
                     total: float | None = None, unit: str | None = None, active: bool = True) -> None:
        self.steps = list(steps or [])
        self.set_model(progress_model(self.steps, current, total, unit), active)

    def set_model(self, model: ProgressModel, active: bool = True, stale: bool = False) -> None:
        """Aplica um `ProgressModel` já calculado (ex.: o da sessão). `stale`: telemetria vencida, barra apagada (nao e progresso vivo)."""
        self.model = model
        self.stale = stale
        self.setToolTip(self.model.text)
        self.animating = self.model.fraction is None and active
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        """Faixa deslizante só se indeterminada, ativa E visível (MC-R24)."""
        if self.animating and self.isVisible():
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def showEvent(self, e) -> None:  # noqa: N802 (Qt)
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e) -> None:  # noqa: N802 (Qt)
        super().hideEvent(e)
        self._sync_timer()

    def _step(self) -> None:
        self.offset = (self.offset + 0.03) % 1.3
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(self, "surface_alt"))
        p.drawRoundedRect(r, rad, rad)
        failed = any(s is StepState.FAILED for _, s in self.steps)
        p.setBrush(_c(self, "text_muted" if self.stale else "danger" if failed else "success"))
        if self.model.fraction is None:
            if not self.animating:                                            # sem medida e sem atividade: só o trilho (nunca um trecho verde parado)
                p.end()
                return
            x = (self.offset - 0.3) * r.width()
            p.drawRoundedRect(QRectF(max(0.0, x), 0, min(r.width() * 0.3, r.width() - max(0.0, x)), r.height()),
                              rad, rad)
        elif self.model.fraction > 0:
            p.drawRoundedRect(QRectF(0, 0, r.width() * self.model.fraction, r.height()), rad, rad)
        p.end()


# ------------------------------------------------------------------------------------------------ LockIndicator
def lock_text(name: str, holder: str | None, held_s: float | None, stale: bool = False) -> tuple[str, str]:
    """(texto, papel). Livre, ocupado (dono e tempo) ou vencido."""
    if stale:
        return f"{name}: vencido", "text_muted"
    if not holder:
        return f"{name}: livre", "success"
    return f"{name}: ocupado por {holder} há {elapsed_text(held_s)}", "warning"


class LockIndicator(StatusIndicator):
    """Pílula de lock; reaproveita a pintura do StatusIndicator com texto próprio."""

    def __init__(self, name: str, parent: QWidget | None = None):
        self.name = name                                                      # antes do super: o __init__ do pai chama
        self._model = lock_text(name, None, None)                             # pill() -> _model
        super().__init__(Activity.IDLE, parent)

    def set_lock(self, holder: str | None, held_s: float | None, stale: bool = False) -> None:
        self._model = lock_text(self.name, holder, held_s, stale)
        self._resize()
        self.update()

    def pill(self) -> tuple[str, str]:
        return self._model


# ================================================================================================ MC-01b
STALE_HEARTBEAT_S = 120.0                                                     # sem heartbeat há mais que isto = STALE


class Connectivity(Enum):
    CONNECTED = "conectado"
    FAILED = "falhou"
    UNKNOWN = "desconhecido"


CONNECT_ROLE = {Connectivity.CONNECTED: "success", Connectivity.FAILED: "danger", Connectivity.UNKNOWN: "text_muted"}


def icons_dir() -> Path:
    return Path(os.environ.get("AGENT_BAR_ICONS") or Path(os.environ.get("APPDATA", "")) / "agent_bar" / "icons")


def logo_pixmap(name: str, size: int) -> QPixmap | None:
    """Logo local do agente (`<icons>/<nome>.png`), nunca baixado em tempo de execução (MC-R03)."""
    safe = "".join(ch for ch in name.lower() if ch.isalnum() or ch in "-_")
    f = icons_dir() / f"{safe}.png"
    if not safe or not f.is_file():
        return None
    pm = QPixmap(str(f))
    return None if pm.isNull() else pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation)


# ------------------------------------------------------------------------------------------------ AgentIcon
class AgentIcon(QWidget):
    """Logo local do agente dentro do ActivityRing, com selo de conectividade (conectividade ≠ atividade, MC-R01).

    Sem logo: monograma com a inicial. O selo tem o estado no tooltip, nunca só por cor."""

    def __init__(self, name: str, size: int = 32, parent: QWidget | None = None):
        super().__init__(parent)
        self.agent = name
        self.connectivity = Connectivity.UNKNOWN
        self.activity = Activity.IDLE
        self.setFixedSize(size, size)
        self.ring = ActivityRing(size, self)
        self.ring.move(0, 0)
        self.ring.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._logo = logo_pixmap(name, int(size * 0.55))
        _themed(self)
        self._tip()

    def set_state(self, connectivity: Connectivity, activity: Activity) -> None:
        self.connectivity, self.activity = connectivity, activity
        self.ring.set_state(activity)
        self._tip()
        self.update()

    def _tip(self) -> None:
        self.setToolTip(f"{self.agent}: {self.connectivity.value} · {LABEL[self.activity]}")

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if self._logo is not None:
            p.drawPixmap((w - self._logo.width()) // 2, (h - self._logo.height()) // 2, self._logo)
        else:
            f = QFont(self.font())
            f.setBold(True)
            f.setPixelSize(max(8, int(h * 0.38)))
            p.setFont(f)
            p.setPen(_c(self, "text"))
            p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self.agent[:1].upper())
        d = max(6, w // 5)                                                    # selo de conectividade
        p.setPen(QPen(_c(self, "bg"), 1.5))
        p.setBrush(_c(self, CONNECT_ROLE[self.connectivity]))
        p.drawEllipse(QRectF(w - d - 1, h - d - 1, d, d))
        p.end()


# ------------------------------------------------------------------------------------------------ SessionChip / Card
@dataclass(frozen=True)
class SessionView:
    """O que a UI sabe de uma sessão. Campo `None`/vazio = desconhecido: não aparece, nunca é preenchido por palpite."""
    id: str
    name: str
    state: Activity = Activity.UNKNOWN
    letter: str | None = None
    goal: str | None = None
    agents: tuple[str, ...] = ()
    model: str | None = None
    task: str | None = None
    stage: str | None = None
    started: float | None = None                       # epoch s
    progress: ProgressModel | None = None
    waiting_reason: str | None = None
    heartbeat_age_s: float | None = None
    updated_age_s: float | None = None                  # idade do checkpoint (fonte sem heartbeat); nao rebaixa o estado
    resources: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    links: tuple[str, ...] = ()                         # PRs/issues
    source: str = "heartbeat"                           # heartbeat | checkpoint | demonstração
    extra: dict = field(default_factory=dict, compare=False)


def effective_state(v: SessionView, stale_s: float = STALE_HEARTBEAT_S) -> Activity:
    """Heartbeat vencido rebaixa um estado ativo para STALE (OBS-R3); ausente não inventa nada."""
    if v.heartbeat_age_s is not None and v.heartbeat_age_s > stale_s and (v.state in SPINNING or v.state in WAITING):
        return Activity.STALE
    return v.state


def session_elapsed(v: SessionView, now: float) -> str:
    return elapsed_text(None if v.started is None else max(0.0, now - v.started))


@dataclass(frozen=True)
class ChipModel:
    letter: str
    text: str
    tooltip: str
    role: str
    state: Activity


def session_chip_model(v: SessionView, now: float | None, max_chars: int = 44) -> ChipModel:
    """`now=None`: o relógio ainda não foi lido."""
    st = effective_state(v)
    known = v.started is not None and now is not None
    elapsed = session_elapsed(v, now) if known else "—"                       # sem início ou sem relógio: "—", nunca "0s"
    text = f"{v.name} {elapsed}"
    if len(text) > max_chars:                                                 # encurta o nome, nunca o tempo
        keep = max(3, max_chars - len(elapsed) - 2)
        text = f"{v.name[:keep]}… {elapsed}"
    lines = [f"{v.name} ({v.id})", status_model(st)[0]]
    for label, val in (("tarefa", v.task), ("modelo", v.model), ("etapa", v.stage), ("espera", v.waiting_reason)):
        if val:
            lines.append(f"{label}: {val}")
    if v.progress is not None:
        lines.append(v.progress.text)
    if v.heartbeat_age_s is not None:
        lines.append(f"heartbeat há {elapsed_text(v.heartbeat_age_s)}")
    elif v.updated_age_s is not None:
        lines.append(f"checkpoint atualizado há {elapsed_text(v.updated_age_s)}")
    if v.source == "demonstração":
        lines.append("DEMONSTRAÇÃO")
    return ChipModel((v.letter or v.name[:1]).upper(), text, "\n".join(lines), status_model(st)[1], st)


def card_rows(v: SessionView, now: float) -> list[tuple[str, str]]:
    """Linhas do corpo expandido. Só campos conhecidos (MC-R10)."""
    rows: list[tuple[str, str]] = []
    pairs = (("Objetivo", v.goal), ("Agentes", ", ".join(v.agents)), ("Modelo", v.model), ("Tarefa atual", v.task),
             ("Etapa", v.stage), ("Tempo decorrido", session_elapsed(v, now) if v.started is not None else None),
             ("Recursos", ", ".join(v.resources)), ("Depende de", ", ".join(v.depends_on)),
             ("Motivo da espera", v.waiting_reason),
             ("Último heartbeat", f"há {elapsed_text(v.heartbeat_age_s)}" if v.heartbeat_age_s is not None else None),
             ("Última atualização", f"há {elapsed_text(v.updated_age_s)}" if v.updated_age_s is not None else None),
             ("Artefatos", ", ".join(v.artifacts)), ("PRs/issues", ", ".join(v.links)))
    for label, val in pairs:
        if val:
            rows.append((label, val))
    if v.source != "heartbeat":
        rows.append(("Origem", v.source))
    return rows


# Chip na BARRA (fundo escuro fixo, sem tema): superfície escura, texto claro e a cor do estado só como acento (REFERENCE-UI).
BAR_CHIP_SURFACE = (34, 34, 42)
BAR_CHIP_TEXT = (236, 236, 240)
BAR_CHIP_ACCENT = {"success": (61, 220, 132), "info": (167, 139, 250), "warning": (255, 194, 51), "danger": (255, 107, 109),
                   "text_muted": (154, 165, 181)}


def bar_chip_colors(role: str) -> tuple[QColor, QColor, QColor]:
    """(superfície, texto, acento) do chip da barra. Independe do tema: a barra pinta o próprio fundo escuro."""
    a = BAR_CHIP_ACCENT.get(role, BAR_CHIP_ACCENT["text_muted"])
    return QColor(*BAR_CHIP_SURFACE), QColor(*BAR_CHIP_TEXT), QColor(*a)


class SessionChip(QWidget):
    """Chip clicável de uma sessão ativa: letra, nome curto, cronômetro. O clique emite `clicked(session_id)`.
    `on_dark=True` (barra flutuante): cores fixas escuras em vez dos tokens do tema."""

    def __init__(self, view: SessionView, on_click=None, parent: QWidget | None = None, on_dark: bool = False):
        super().__init__(parent)
        self.view = view
        self.on_dark = on_dark
        self.on_click = on_click
        self.model = session_chip_model(view, None)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(26)
        _themed(self)
        self.tick(None)

    def tick(self, now: float | None) -> None:
        self.model = session_chip_model(self.view, now)
        self.setToolTip(self.model.tooltip)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance(self.model.text) + 44)
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt)
        if e.button() == Qt.MouseButton.LeftButton and self.on_click:
            self.on_click(self.view.id)
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        if self.on_dark:
            surface, text, c = bar_chip_colors(self.model.role)
        else:
            surface, text, c = _c(self, "surface"), _c(self, "text"), _c(self, self.model.role)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(c, 1))
        p.setBrush(surface)
        p.drawRoundedRect(r, 6, 6)
        badge = QRectF(4, 4, r.height() - 7, r.height() - 7)
        fill = QColor(c)
        fill.setAlpha(60)
        p.setBrush(fill)
        p.drawRoundedRect(badge, 4, 4)
        p.setPen(text)
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, self.model.letter)
        p.drawText(QRectF(badge.right() + 6, 0, r.width() - badge.right() - 8, r.height()),
                   Qt.AlignmentFlag.AlignVCenter, self.model.text)
        p.end()


SESSION_WORD = {Activity.IDLE: "concluída", Activity.RUNNING: "em execução", Activity.BACKGROUND_RUNNING: "em execução (2º plano)"}


class SessionStatusIndicator(StatusIndicator):
    """Selo do card de sessão: usa as palavras da sessão ("EM EXECUÇÃO"/"CONCLUÍDA"); os demais estados mantêm o rótulo comum."""

    def pill(self) -> tuple[str, str]:
        word, role = status_model(self.state)
        return SESSION_WORD.get(self.state, word.lower()).upper(), role


class SessionCard(QWidget):
    """Card de sessão: cabeçalho (letra, nome, estado, tempo), barra de progresso e corpo expansível."""

    def __init__(self, view: SessionView, parent: QWidget | None = None):
        super().__init__(parent)
        self.view = view
        self.expanded = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        head = QHBoxLayout()
        self.letter = QLabel()
        self.letter.setObjectName("letter")                                   # selo quadrado com a letra da sessão
        self.letter.setFixedSize(26, 26)
        self.letter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.letter.setTextFormat(Qt.TextFormat.PlainText)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.status = SessionStatusIndicator(Activity.UNKNOWN)
        self.toggle = QPushButton("▸")
        self.toggle.setFixedWidth(24)
        self.toggle.setToolTip("Expandir / recolher")
        self.toggle.clicked.connect(self._on_toggle)                          # método (não lambda): não prende o card
        head.addWidget(self.letter)
        head.addWidget(self.title, 1)
        head.addWidget(self.status)
        head.addWidget(self.toggle)
        self.sub = QLabel()
        self.sub.setTextFormat(Qt.TextFormat.PlainText)
        self.sub.setWordWrap(True)                                            # tarefa longa quebra linha: nunca empurra a coluna direita para fora
        self.task = QLabel()                                                  # tarefa atual numa linha propria (so o que a sessao declarou)
        self.task.setTextFormat(Qt.TextFormat.PlainText)
        self.task.setWordWrap(True)
        self.bar = WorkflowProgress()
        self.ptext = QLabel()                                                 # texto do progresso (só o que o modelo prova)
        self.ptext.setTextFormat(Qt.TextFormat.PlainText)
        prow = QHBoxLayout()
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.ptext)
        self.body = QLabel()
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setWordWrap(True)
        self.body.setVisible(False)
        lay.addLayout(head)
        lay.addWidget(self.sub)
        lay.addWidget(self.task)
        lay.addLayout(prow)
        lay.addWidget(self.body)
        _themed(self)
        self.on_theme()
        self.update_view(view, 0.0)

    def on_theme(self) -> None:
        """O card pinta a superfície com o tema; os rótulos usam o texto do MESMO tema (nunca o cinza herdado do painel)."""
        c = _c(self, "text")
        a = _c(self, "accent")
        a, fg = _badge_colors(a)                                                            # texto legível sobre o selo em qualquer tema
        self.setStyleSheet(f"QLabel {{ color: rgb({c.red()},{c.green()},{c.blue()}); }}"
                           f"QLabel#letter {{ background: rgb({a.red()},{a.green()},{a.blue()}); color: {fg};"
                           f" border-radius: 5px; font-weight: bold; }}")

    def update_view(self, view: SessionView, now: float) -> None:
        self.view = view
        st = effective_state(view)
        self.letter.setText((view.letter or view.name[:1]).upper())
        self.title.setText(view.name + (f"   {session_elapsed(view, now)}" if view.started is not None else ""))
        self.status.set_state(st)
        self.sub.setText(" · ".join(x for x in (" + ".join(view.agents), view.goal, f"modelo {view.model}" if view.model else "") if x))
        self.sub.setVisible(bool(self.sub.text()))
        self.task.setText(view.task or "")
        self.task.setVisible(bool(view.task))
        active = st in SPINNING
        model = view.progress if view.progress is not None else progress_model()
        self.bar.set_model(model, active, stale=st is Activity.STALE)
        self.ptext.setText(model.text if model.fraction is not None or active else "sem medida")
        self.body.setText("\n".join(f"{k}: {v}" for k, v in card_rows(view, now)))
        self.update()

    def _on_toggle(self, *_checked) -> None:
        self.set_expanded(not self.expanded)

    def set_expanded(self, on: bool) -> None:
        self.expanded = on
        self.body.setVisible(on)
        self.toggle.setText("▾" if on else "▸")

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(_c(self, status_model(effective_state(self.view))[1]), 1))
        p.setBrush(_c(self, "surface"))
        p.drawRoundedRect(r, 8, 8)
        p.end()


# ------------------------------------------------------------------------------------------------ ExecutorChip
class ExecPhase(Enum):
    OPEN = "processo aberto"
    LOADED = "modelo carregado"
    EXECUTING = "executando"


def executor_chip_model(label: str, phase: ExecPhase, elapsed_s: float | None, session: str | None = None,
                        max_chars: int = 18) -> ChipModel:
    """Só EXECUTING é atividade (anel gira). Sessão desconhecida é dita, nunca adivinhada (MC-R07)."""
    t = elapsed_text(elapsed_s)
    text = f"{label} {t}" if phase is ExecPhase.EXECUTING else f"{label} · {phase.value}"
    if len(text) > max_chars:
        keep = max(3, max_chars - len(t) - 2)
        text = f"{label[:keep]}… {t}" if phase is ExecPhase.EXECUTING else text[:max_chars - 1] + "…"
    tip = f"{label} — {phase.value}" + (f" há {t}" if phase is ExecPhase.EXECUTING else "") \
        + f"\nsessão: {session or 'desconhecida'}"
    state = Activity.RUNNING if phase is ExecPhase.EXECUTING else Activity.IDLE
    return ChipModel(label[:1].upper(), text, tip, status_model(state)[1], state)


class ExecutorChip(QWidget):
    """Executor do motor: anel (gira só executando) + nome curto + tempo; tooltip com fase e sessão."""

    def __init__(self, label: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.label = label
        h = QHBoxLayout(self)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(4)
        self.ring = ActivityRing(16, self)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        h.addWidget(self.ring)
        h.addWidget(self.text)
        self.set_run(ExecPhase.OPEN, None)

    def set_run(self, phase: ExecPhase, elapsed_s: float | None, session: str | None = None) -> None:
        m = executor_chip_model(self.label, phase, elapsed_s, session)
        self.text.setText(m.text)
        self.setToolTip(m.tooltip)
        self.ring.set_state(m.state)
