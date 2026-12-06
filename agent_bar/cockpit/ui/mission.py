"""mission.py — componentes do Mission Control (P2S-AGENT-BAR-MISSION-CONTROL-002 §3, MC-01a).

Entram no DS-R3 da P2S-STUDIO-DESIGN-SYSTEM-001: cada um pinta só com PAPÉIS do tema ativo (nunca hex), declara os
estados e tem o "modelo" (texto, fração, papel de cor) separado da pintura para ser testado sem tela.

Regras herdadas:
- OBS-R2 / MC-R14: sem unidade mensurável não há percentual; a barra vira indeterminada.
- OBS-R3 / MC-R18: amostra vencida = STALE (com a idade); ausente = UNKNOWN.
- Estado nunca só por cor: todo indicador tem palavra.

Este módulo traz ActivityRing, StatusIndicator, ResourceMeter, WorkflowProgress e LockIndicator. AgentIcon, SessionChip,
SessionCard, ExecutorChip e TraceWaterfall vêm na MC-01b.
"""
from __future__ import annotations

import weakref
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from agent_bar.activity import LABEL, SPINNING, WAITING, Activity, elapsed_text
from agent_bar.cockpit.ui.theme.qt import manager

# ------------------------------------------------------------------------------------------------ tema vivo
_LIVE: "weakref.WeakSet[QWidget]" = weakref.WeakSet()
_HOOKED = False


def _themed(widget: QWidget) -> None:
    """Registra o widget para repintar quando o tema mudar (sem guardar referência forte)."""
    global _HOOKED
    _LIVE.add(widget)
    if not _HOOKED:
        manager().on_change(lambda _t: [w.update() for w in list(_LIVE)])
        _HOOKED = True


def _color(role: str) -> QColor:
    return QColor(manager().current.color(role))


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
        c = _color(role)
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
        if self.mode is RingMode.SPINNING:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        self.setToolTip(LABEL[state])
        self.update()

    def _step(self) -> None:
        self.angle = (self.angle + 12) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        mode = self.mode
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(2.0, self.width() / 10)
        r = QRectF(self.rect()).adjusted(w, w, -w, -w)
        track = _color("border")
        p.setPen(QPen(track, w))
        p.drawEllipse(r)
        if mode is RingMode.SPINNING:
            p.setPen(QPen(_color("success"), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(r, int(-self.angle * 16), 100 * 16)
        elif mode is RingMode.WAITING:
            p.setPen(QPen(_color("warning"), w, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(r)
        elif mode is RingMode.STALE:
            p.setPen(QPen(_color("text_muted"), w, Qt.PenStyle.DashLine))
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
    if value is None:
        return MeterModel("desconhecido", None, "text_muted")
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


class ResourceMeter(QWidget):
    """Rótulo + valor + barra. A barra some (só trilho) quando a fração não é confiável."""

    def __init__(self, label: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.label = label
        self.model = meter_model(None)
        self.setMinimumSize(160, 18)
        _themed(self)

    def set_value(self, value: float | None, limit: float | None = None, unit: str = "%",
                  age_s: float | None = None) -> None:
        self.model = meter_model(value, limit, unit, age_s)
        self.setToolTip(f"{self.label}: {self.model.text}")
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        label_w = self.width() * 0.22
        text_w = self.width() * 0.38
        p.setPen(_color("text"))
        p.drawText(QRectF(0, 0, label_w, h), Qt.AlignmentFlag.AlignVCenter, self.label)
        p.setPen(_color("text_muted") if self.model.fraction is None else _color("text"))
        p.drawText(QRectF(label_w, 0, text_w - 6, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   self.model.text)
        bar = QRectF(label_w + text_w, h / 2 - 3, self.width() - label_w - text_w - 1, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_color("surface_alt"))
        p.drawRoundedRect(bar, 3, 3)
        if self.model.fraction:
            p.setBrush(_color(self.model.role))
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
    if current is not None and total and unit:
        frac = min(max(current / total, 0.0), 1.0)
        return ProgressModel(frac, f"{round(frac * 100)}% ({_num(current)}/{_num(total)} {unit})")
    if steps:
        done = sum(1 for _, s in steps if s is StepState.DONE)
        cur = next((name for name, s in steps if s in (StepState.CURRENT, StepState.FAILED)), None)
        where = f": {cur}" if cur else ""
        return ProgressModel(done / len(steps), f"etapa {min(done + 1, len(steps))} de {len(steps)}{where}")
    return ProgressModel(None, "em andamento")


class WorkflowProgress(QWidget):
    """Barra de progresso genérica (MC-R13). Indeterminada = faixa deslizante, com timer só enquanto visível."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.model = progress_model()
        self.steps: list[tuple[str, StepState]] = []
        self.offset = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._step)
        self.setMinimumSize(120, 8)
        self.setMaximumHeight(8)
        _themed(self)

    def set_progress(self, steps: list[tuple[str, StepState]] | None = None, current: float | None = None,
                     total: float | None = None, unit: str | None = None, active: bool = True) -> None:
        self.steps = list(steps or [])
        self.model = progress_model(self.steps, current, total, unit)
        self.setToolTip(self.model.text)
        if self.model.fraction is None and active:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def _step(self) -> None:
        self.offset = (self.offset + 0.03) % 1.3
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_color("surface_alt"))
        p.drawRoundedRect(r, rad, rad)
        failed = any(s is StepState.FAILED for _, s in self.steps)
        p.setBrush(_color("danger" if failed else "success"))
        if self.model.fraction is None:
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
        self.name = name
        self._model = lock_text(name, None, None)
        super().__init__(Activity.IDLE, parent)

    def set_lock(self, holder: str | None, held_s: float | None, stale: bool = False) -> None:
        self._model = lock_text(self.name, holder, held_s, stale)
        self._resize()
        self.update()

    def pill(self) -> tuple[str, str]:
        return self._model
