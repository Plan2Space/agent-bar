"""window.py — barra flutuante (PySide6) + painel expandido compacto (FP-058). So interface: coleta e controles vem de collectors/controls.
A coleta roda em thread propria; a UI so recebe `Snapshot` por sinal. Acoes demoradas (parar/reiniciar) rodam fora da thread de UI e
o resultado REAL aparece na linha de status do painel (nenhum botao aparenta sucesso quando a acao falhou)."""
from __future__ import annotations

import dataclasses
import datetime as dt
import html
import math
import os
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QFileInfo,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileIconProvider,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from agent_bar import collectors as col
from agent_bar import controls as ctl
from agent_bar import geometry as geo
from agent_bar import layout_prefs as lp
from agent_bar import settings as cfg
from agent_bar.activity import LABEL as ACT_LABEL
from agent_bar.activity import SPINNING, WAITING, Activity, AgentActivity, EngineRun, elapsed_text
from agent_bar.agent_roles import load_roles
from agent_bar.bar_widgets import ResourceStack, WorkflowBlock, brand_cube, featured_workflow
from agent_bar.cockpit.ui.mission import SessionChip, TitleIcon, glyph_icon
from agent_bar.cockpit.ui.theme import catalog
from agent_bar.cockpit.ui.theme.drawing import (
    LOGO_CODEX_INK,
    LOGO_CODEX_PLATE,
    LOGO_OLLAMA_EAR,
    LOGO_OLLAMA_FACE,
)
from agent_bar.cockpit.ui.theme.qt import palette as theme_palette
from agent_bar.core import AppCore, Worker  # noqa: F401 - Worker reexportado (compatibilidade)
from agent_bar.inbox import Inbox, human_inbox, waited
from agent_bar.models import Level, Snapshot, still_collecting
from agent_bar.operations_view import OperationsView
from agent_bar.p2s_sessions import undeclared_lock, undeclared_sketchup
from agent_bar.panel_cards import (
    CARD_CSS,
    LOCK_ROWS,
    LocksCard,
    QueuesCard,
    ResourcesPanel,
    RolesCard,
    SessionsPanel,
    ago,
    card_title,
    views_from_p2s,
)
from agent_bar.resource_strip import expired, strip_model
from agent_bar.session_views import bar_sessions, state_rank
from agent_bar.trace_view import live_vray_mode

COLORS = {Level.GREEN: "#3ddc84", Level.BLUE: "#4aa8ff", Level.YELLOW: "#ffc233", Level.RED: "#ff4d4f", Level.GRAY: "#8a8f98"}
LEVEL_NAME = {Level.GREEN: "conectado", Level.BLUE: "trabalhando", Level.YELLOW: "atencao", Level.RED: "erro", Level.GRAY: "desconectado / sem integracao"}
BTN_CSS = ("QPushButton{background:#2a2a30;color:#ddd;border:0;border-radius:6px;padding:4px 6px;font-size:11px}"
           "QPushButton:hover{background:#3a3a44}QPushButton:disabled{color:#666}")


AGENT_COLOR = {"Claude": "#d97757", "GitHub": "#e6e6e6", "Ollama": "steelblue", "Codex": "mediumpurple"}
BAR_W = 640
BAR_H = 78                                                                       # cabem 5 linhas de recursos empilhados
BAR_PAD_V = 4                                                                    # folga de cima e de baixo: em Segoe UI as 5 linhas pedem 70
SCREEN_MARGIN = 40                                                               # a barra nunca passa disto da largura do monitor
ENGINE_MAX = 2                                                                   # chips do motor na faixa; o resto vira +N
TIMER_CSS = f"color:{COLORS[Level.GRAY]};font-size:9px"
CHIP_CSS = f"color:{AGENT_COLOR['GitHub']};font-size:11px"                           # rotulo do chip do motor (nome + tempo)
_CUSTOM: dict[str, QPixmap | None] = {}


def icons_dir() -> Path:
    return Path(os.environ.get("AGENT_BAR_ICONS") or Path(os.environ.get("APPDATA", ".")) / "agent_bar" / "icons")


def custom_logo(name: str) -> QPixmap | None:
    """Logo oficial que o dono colocar em `%APPDATA%\\agent_bar\\icons\\<agente>.png` (claude.png, github.png) substitui o desenho padrao."""
    if name not in _CUSTOM:
        f = icons_dir() / f"{name.lower()}.png"
        pm = QPixmap(str(f)) if f.is_file() else None
        if (pm is None or pm.isNull()) and name in LOCAL_EXE:                  # icone do proprio executavel instalado (local)
            exe = LOCAL_EXE[name]()
            if exe.is_file():
                ic = QFileIconProvider().icon(QFileInfo(str(exe)))
                pm = None if ic.isNull() else ic.pixmap(64, 64)
        _CUSTOM[name] = pm if pm is not None and not pm.isNull() else None
    return _CUSTOM[name]


def _pen(color: str, width: float) -> QPen:
    return QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _logo_claude(p: QPainter, size: float, phase: int, color: str) -> None:
    """Estrela de 8 pontas que gira e pulsa: o "cozinhando" do Claude Code."""
    p.translate(size / 2, size / 2)
    p.rotate(phase * 7 % 360)
    pulse = 0.72 + 0.28 * math.sin(phase * 0.4)
    p.setPen(_pen(color, size * 0.12))
    for i in range(8):
        p.save()
        p.rotate(i * 45)
        p.drawLine(QPointF(0, -size * 0.10), QPointF(0, -size * 0.44 * (pulse if i % 2 else 1.0)))
        p.restore()


def _logo_orbit(p: QPainter, size: float, phase: int, color: str) -> None:
    """Anel com um ponto em orbita: consultando o GitHub."""
    p.setPen(_pen("#4a4f57", size * 0.08))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(size * 0.12, size * 0.12, size * 0.76, size * 0.76))
    a = math.radians(phase * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(size / 2 + math.cos(a) * size * 0.38, size / 2 + math.sin(a) * size * 0.38), size * 0.11, size * 0.11)


def _logo_mono(text: str):
    def paint(p: QPainter, size: float, phase: int, color: str) -> None:        # noqa: ARG001
        """Monograma neutro: usado so quando o executavel local nao tem icone proprio (dito na matriz)."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(0, 0, size, size))
        f = p.font()
        f.setPixelSize(max(6, int(size * 0.45)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(30, 30, 34))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, text)
    return paint


def _logo_ollama(p: QPainter, size: float, phase: int, color: str) -> None:        # noqa: ARG001
    """Cabeça de lhama estilizada (orelhas, rosto, olhos, focinho): o ícone padrão só quando o executável não tem o próprio."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(LOGO_OLLAMA_FACE))
    for dx in (0.22, 0.58):                                                       # orelhas longas
        p.drawRoundedRect(QRectF(size * dx, size * 0.02, size * 0.20, size * 0.42), size * 0.10, size * 0.10)
    p.drawRoundedRect(QRectF(size * 0.16, size * 0.28, size * 0.68, size * 0.62), size * 0.30, size * 0.30)      # rosto
    p.setBrush(QColor(30, 30, 34))
    for dx in (0.34, 0.60):                                                       # olhos
        p.drawEllipse(QRectF(size * dx, size * 0.46, size * 0.07, size * 0.09))
    p.setBrush(QColor(LOGO_OLLAMA_EAR))
    p.drawRoundedRect(QRectF(size * 0.34, size * 0.60, size * 0.32, size * 0.22), size * 0.11, size * 0.11)      # focinho
    p.setBrush(QColor(30, 30, 34))
    p.drawEllipse(QRectF(size * 0.465, size * 0.64, size * 0.07, size * 0.05))


def _logo_codex(p: QPainter, size: float, phase: int, color: str) -> None:
    """Terminal com prompt ">_": o Codex CLI não tem ícone de executável; o desenho diz o que ele é."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(LOGO_CODEX_PLATE))
    p.drawRoundedRect(QRectF(0, size * 0.08, size, size * 0.84), size * 0.22, size * 0.22)
    p.setPen(_pen(LOGO_CODEX_INK, size * 0.11))
    p.drawLine(QPointF(size * 0.26, size * 0.34), QPointF(size * 0.46, size * 0.50))
    p.drawLine(QPointF(size * 0.46, size * 0.50), QPointF(size * 0.26, size * 0.66))
    if phase % 8 < 5:                                                             # cursor piscando só enquanto trabalha
        p.drawLine(QPointF(size * 0.54, size * 0.68), QPointF(size * 0.76, size * 0.68))


LOGO_PAINTERS = {"Claude": _logo_claude, "GitHub": _logo_orbit, "Ollama": _logo_ollama, "Codex": _logo_codex}
LOCAL_EXE = {"Ollama": lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"}   # Codex: shim npm sem icone
LOCAL_AGENTS = ("Ollama", "Codex")


STALE_S = 120.0                                                                  # leitura de atividade mais velha que isso = STALE
STALL_MIN_S, STALL_CYCLES = 30.0, 5                                              # sem coleta nova por tanto tempo = coleta parada


def agent_title(name: str, act: AgentActivity) -> str:
    """Nome do agente com a contagem ao lado ("Claude 2"), so quando ha execucao comprovada."""
    return f"{name} {act.running}" if act.state in SPINNING and act.running else name


def agent_subline(act: AgentActivity) -> str:
    """Linha sob o nome (REFERENCE-UI: "ativos"/"ocioso"): só o que a leitura prova. Sem leitura = "sem leitura", nunca "ocioso"."""
    if act.word():
        return act.word()                                                     # "carregado" não é "ocioso"
    if act.state in SPINNING:
        return "ativos" if act.running > 1 else "ativo"
    if act.state in WAITING:
        return "aguardando"
    if act.state is Activity.IDLE:
        return "ocioso"
    if act.state is Activity.FAILED:
        return "falhou"
    return "sem leitura"


def agent_tooltip(a, act: AgentActivity) -> str:
    """Tooltip do logo: conexao numa linha, atividade comprovada e de onde veio cada numero."""
    hb = "nunca" if act.last_heartbeat is None else dt.datetime.fromtimestamp(act.last_heartbeat).strftime("%H:%M:%S")
    return "\n".join([f"{a.name} — conexão: {LEVEL_NAME[a.level]} ({a.label})",
                      f"atividade: {act.state.value} — {act.word() or ACT_LABEL[act.state]}"
                      + (f" · {act.running} em execução" if act.running else ""),
                      *act.lines, f"último heartbeat: {hb}", "clique para abrir o painel"])


ENGINE_MONO = {"sketchup": "SU", "vray": "V", "blender": "B", "ollama": "AI", "tests": "\u2713"}
_EXE_ICON: dict[str, QPixmap | None] = {}


def engine_pixmap(run: EngineRun, size: int = 18) -> QPixmap:
    """Icone do proprio executavel (local, do Windows); sem executavel legivel, monograma desenhado."""
    if run.kind not in OWN_ICON_KINDS:
        return _mono_pixmap(run, size)
    if run.exe not in _EXE_ICON:
        pm = None
        if run.exe and os.path.isfile(run.exe):
            ic = QFileIconProvider().icon(QFileInfo(run.exe))
            pm = None if ic.isNull() else ic.pixmap(size, size)
        _EXE_ICON[run.exe] = pm
    if _EXE_ICON[run.exe] is not None:
        return _EXE_ICON[run.exe]
    return _mono_pixmap(run, size)


def _mono_pixmap(run: EngineRun, size: int) -> QPixmap:
    """Monograma desenhado: usado quando o executavel nao tem icone proprio que identifique a execucao."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(COLORS[Level.BLUE]))
    p.drawEllipse(QRectF(0, 0, size, size))
    f = p.font()
    f.setPixelSize(int(size * 0.5))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor(AGENT_COLOR["GitHub"]))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, ENGINE_MONO.get(run.kind, "?"))
    p.end()
    return pm


ENGINE_SHORT = {"sketchup": "SketchUp", "vray": "V-Ray", "blender": "Blender", "ollama": "Ollama", "tests": "Testes"}
OWN_ICON_KINDS = {"sketchup", "vray", "blender", "ollama"}                  # tests roda em python.exe: o icone do Python enganaria
CHIP_LABEL_MAX = 16                                                          # caracteres visiveis por chip (nome + tempo)


def chip_text(run: EngineRun, elapsed: str, mode: str | None = None) -> str:
    """Rotulo curto e legivel sozinho: "Testes 3:12", "SketchUp ×2 1:05". Nunca passa de CHIP_LABEL_MAX."""
    count = run.label.rsplit("×", 1)[1] if "×" in run.label else ""
    name = ENGINE_SHORT.get(run.kind, run.label) + (f" {mode.upper()}" if mode and run.kind == "vray" else "") + (f" ×{count}" if count else "")
    room = CHIP_LABEL_MAX - len(elapsed) - 1                                 # o tempo nunca e cortado; o nome encolhe
    if len(name) > room:
        name = name[:max(1, room - 1)] + "…"
    return f"{name} {elapsed}"


def _group_sep(parent: QWidget) -> QFrame:
    """Linha vertical discreta entre grupos da barra (agentes | sessoes/executores | recursos)."""
    f = QFrame(parent)
    f.setFixedSize(1, 30)
    f.setStyleSheet("background:rgba(255,255,255,38);border:0")
    return f


def stalled_view(view):
    """Sessão que "executava" ou "esperava" na última leitura não está provando nada agora."""
    return dataclasses.replace(view, state=Activity.STALE) if view.state in (*SPINNING, *WAITING) else view


class EngineChip(QWidget):
    """Execucao do motor viva: icone reconhecivel + rotulo curto com o tempo ("Testes 3:12"); tooltip com o nome completo."""

    def __init__(self, run: EngineRun, parent: QWidget | None = None):
        super().__init__(parent)
        self.run = run
        self.show_timer = True
        self.mode: str | None = None                                         # "cpu"/"gpu" só quando um span V-Ray vivo declara
        self.stale = False
        self.setObjectName("enginePill")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(24)
        self.setStyleSheet("#enginePill{background:rgba(255,255,255,14);border:1px solid rgba(255,255,255,40);border-radius:10px}")
        h = QHBoxLayout(self)
        h.setContentsMargins(7, 1, 7, 1)
        h.setSpacing(4)
        self.dot = QLabel("●")                                               # ponto vivo: o processo está na tabela agora
        self.dot.setStyleSheet("color: rgb(61,220,132); font-size: 8px;")
        self.icon = QLabel()
        self.icon.setPixmap(engine_pixmap(run))
        self.clock = QLabel()                                                # nome curto + cronometro, ao lado do icone
        self.clock.setStyleSheet(CHIP_CSS)
        h.addWidget(self.icon)
        h.addWidget(self.clock)
        h.addWidget(self.dot)

    def tick(self, now: float) -> None:
        elapsed = elapsed_text(None if self.run.started is None else now - self.run.started)
        text = chip_text(self.run, elapsed, self.mode) if self.show_timer else chip_text(self.run, "", self.mode).strip()
        self.clock.setText(text)
        verb = "na última leitura, rodando há" if self.stale else "rodando há"
        self.setToolTip(f"{self.run.label} — {verb} {elapsed} — pid {self.run.pid}"
                        + (f"\n{self.run.exe}" if self.run.exe else ""))

    def set_stale(self, on: bool) -> None:
        """Coleta parada: o ponto deixa de ser verde, porque não há mais prova de que o processo vive."""
        self.stale = on
        self.dot.setText("○" if on else "●")
        self.dot.setStyleSheet(f"color: rgb{(150, 150, 158) if on else (61, 220, 132)}; font-size: 8px;")


BRAND_ICON = Path(__file__).resolve().parents[1] / "launchers" / "agent_bar.ico"          # asset do próprio repositório (sem download)


class BrandBlock(QWidget):
    """Cubo da marca e "Plan2Space / P2S Studio" (referencia do dono)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.logo = QLabel()
        self.logo.setPixmap(brand_cube(36, 3.0))
        col = QVBoxLayout()
        col.setSpacing(0)
        self.name = QLabel("Plan2Space")
        self.name.setStyleSheet("color: rgb(240,240,240); font-size: 14px; font-weight: 700;")
        self.sub = QLabel("P2S Studio")
        self.sub.setStyleSheet("color: rgb(189,189,196); font-size: 11px;")
        col.addStretch()
        col.addWidget(self.name)
        col.addWidget(self.sub)
        col.addStretch()
        h.addWidget(self.logo)
        h.addLayout(col)

    def set_compact(self, on: bool) -> None:
        """Monitor estreito: só o logo (o texto "Plan2Space / P2S Studio" é o primeiro a ceder)."""
        show_text = not on or not self.logo.isVisibleTo(self)                   # sem logo o texto e a marca: nunca some
        if self.name.isVisibleTo(self) == show_text and self.sub.isVisibleTo(self) == show_text:
            return
        self.name.setVisible(show_text)
        self.sub.setVisible(show_text)
        self.layout().invalidate()
        self.layout().activate()                                                 # senao o minimo da barra enxerga o tamanho antigo ate o proximo evento
        self.updateGeometry()


class StatusIcon(QWidget):
    """Logo do agente SEMPRE visivel (PNG do dono em %APPDATA%\\agent_bar\\icons ou o desenho padrao) + selo na cor da CONEXAO
    (verde conectado, cinza sem integracao, ambar atencao, vermelho erro); TRABALHANDO = anel girando em volta do logo."""
    SIZE = 30

    def __init__(self, name: str, parent: QWidget | None = None, *, seal: bool = True):
        super().__init__(parent)
        self.name, self.level, self.activity, self.phase = name, Level.GRAY, Activity.UNKNOWN, 0
        self.seal = seal                                                        # False = so o logo (card de papeis: o estado MEDIDO vai em texto)
        self.px = self.SIZE
        self.setFixedSize(self.px, self.px)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)       # arrastar a barra pelo icone

    def set_px(self, px: int) -> None:
        if px != self.px:
            self.px = px
            self.setFixedSize(px, px)
            self.update()

    @property
    def working(self) -> bool:
        """So gira com atividade COMPROVADA (activity.py); conexao verde nao e trabalho."""
        return self.activity in SPINNING

    def set_state(self, level: Level, activity: Activity) -> None:
        if (level, activity) != (self.level, self.activity):
            self.level, self.activity = level, activity
            self.update()

    def paintEvent(self, _e) -> None:                                           # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = float(self.px)
        inner = size * 0.64                                                     # o logo fica dentro do anel
        off = (size - inner) / 2
        logo = custom_logo(self.name)
        p.save()
        if logo is not None:
            p.drawPixmap(QRectF(off, off, inner, inner).toRect(), logo)
        else:
            p.translate(off, off)
            LOGO_PAINTERS[self.name](p, inner, self.phase if self.working else 0, AGENT_COLOR[self.name])
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        ring = QRectF(size * 0.06, size * 0.06, size * 0.88, size * 0.88)
        if self.working:                                                        # EXECUTANDO: anel na cor da empresa girando; logo parado
            p.setPen(_pen(AGENT_COLOR[self.name], size * 0.1))
            p.drawArc(ring, -(self.phase * 24 % 360) * 16, 270 * 16)
        elif self.activity in WAITING:                                          # ESPERANDO: anel ambar parado (tracejado)
            pen = _pen(COLORS[Level.YELLOW], size * 0.08)
            pen.setStyle(Qt.PenStyle.DotLine)
            p.setPen(pen)
            p.drawEllipse(ring)
        if not self.seal:
            p.end()
            return
        d = size * 0.32                                                         # selo separado: CONEXAO
        badge = QRectF(size - d - 0.5, size - d - 0.5, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(COLORS[Level.RED if self.activity is Activity.FAILED else self.level]))
        p.drawEllipse(badge)
        if self.activity in (Activity.UNKNOWN, Activity.STALE):                 # sem prova de atividade: "?" no selo
            p.setBrush(QColor(COLORS[Level.GRAY]))
            p.drawEllipse(badge)
            f = p.font()
            f.setPixelSize(max(6, int(d)))
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(AGENT_COLOR["GitHub"]))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "?")
        p.end()


def dot(level: Level, name: str | None = None) -> str:
    """Bolinha da cor da conexao; quando o agente esta TRABALHANDO (azul) o glifo de trabalho na cor do proprio agente."""
    if level is Level.BLUE:
        return f'<span style="color:{AGENT_COLOR.get(name or "", COLORS[Level.BLUE])};font-size:13px">&#10043;</span>'
    return f'<span style="color:{COLORS[level]};font-size:13px">&#9679;</span>'


def hhmm(iso_text: str | None) -> str:
    t = col.parse_iso(iso_text)
    return "-" if t is None else t.astimezone().strftime("%H:%M:%S")


def esc(text: str) -> str:
    return html.escape(text or "")


def screen_areas() -> list[geo.Rect]:
    """Area util (sem barra de tarefas) de cada monitor, em pixels logicos (Qt ja aplica a escala DPI de cada monitor)."""
    out = []
    for s in QGuiApplication.screens():
        g = s.availableGeometry()
        out.append(geo.Rect(g.left(), g.top(), g.width(), g.height()))
    return out


QUEUE_LABEL = {"pronto": ("#3ddc84", "pronto{s} para você mergear"), "corrigir": ("#ffc233", "a corrigir"), "conflito": ("#ff6b6d", "com conflito"),
               "ci": ("#ff6b6d", "com CI falhando"), "aguarda": ("#8fb4ff", "aguardando revisão"), "rascunho": ("#8a8f98", "rascunho")}


def age_text(s: int) -> str:
    return f"{s // 86400}d" if s >= 86400 else f"{s // 3600}h" if s >= 3600 else f"{s // 60}min" if s >= 60 else f"{s}s"


def board_html(b) -> str:
    """Project selecionado (nome, link, id), contagens e itens lidos AGORA. Erro = INDISPONIVEL com o motivo, sem numero nenhum."""
    url = b.url or f"https://github.com/orgs/{b.org}/projects/{b.number}"
    name = esc(b.title or f"{b.org} Project #{b.number}")
    head = (f"<b>Board</b> <a href=\"{esc(url)}\" style='color:#8fb4ff'>{name}</a> "
            f"<span style='color:#6d6d75'>#{b.number} · {esc(b.node_id or 'id ?')}</span>")
    if still_collecting(b.error):
        return head + f"<br><i>{esc(b.error)}</i>"
    if b.error:
        return head + f"<br><b style='color:#ff6b6d'>INDISPONÍVEL</b> <span style='color:#ff9a9b'>{esc(b.error)}</span>"
    cols = " &middot; ".join(f"{esc(k)} <b>{v}</b>" for k, v in b.counts.items())
    order = {k: i for i, k in enumerate(b.counts)}
    rows = sorted(b.items, key=lambda i: (order.get(i.status, 99), i.task_id or "~", i.ref))
    items = "<br>".join(f"&bull; <b>{esc(i.task_id or '-')}</b> <span style='color:#9a9aa2'>{esc(i.status)} · {esc(i.ref)}</span>" for i in rows[:30])
    more = f"<br><span style='color:#6d6d75'>+{len(rows) - 30} itens</span>" if len(rows) > 30 else ""
    return (head + f"<br>{cols} <span style='color:#6d6d75'>({b.total} itens · lido {hhmm(b.synced)})</span>"
            + (f"<br>{items}{more}" if items else ""))


def inbox_html(inbox: Inbox) -> str:
    """Topo do painel: o que espera o Felipe (HIGH aguardando no HEAD atual), do mais antigo para o mais novo."""
    head = "<b style='color:#ffc233'>Precisa de você?</b>"
    if inbox.state != "lido" and still_collecting(inbox.reason):
        return f"{head} <i>{esc(inbox.reason)}</i>"
    if inbox.state != "lido":
        return f"{head} <b style='color:#ff6b6d'>INDISPONÍVEL</b> <span style='color:#ff9a9b'>{esc(inbox.reason)}</span>"
    extra = f" <span style='color:#ff9a9b'>({inbox.unreadable} PR(s) não lidos: erro de leitura)</span>" if inbox.unreadable else ""
    when = f" <span style='color:#6d6d75'>(lido {hhmm(inbox.collected_at)})</span>" if inbox.collected_at else ""
    if not inbox.items:
        return f"{head} <span style='color:#3ddc84'>nada aguardando você</span>{extra}{when}"
    rows = []
    for i in inbox.items:
        name = esc(i.pr_ref.split("/")[-1])
        link = f"<a href=\"{esc(i.url)}\" style='color:#8fb4ff'>{name}</a>" if i.url.startswith("https://github.com/") else name
        if i.reviewer_verdict:
            rlink = f" <a href=\"{esc(i.reviewer_url)}\" style='color:#8fb4ff'>ver</a>" if i.reviewer_url.startswith("https://github.com/") else ""
            rec = f"revisor {esc(inbox.reviewer)}: <b>{esc(i.reviewer_verdict)}</b> {esc(i.reviewer_note[:90])}{rlink}"
        else:
            rec = f"revisor {esc(inbox.reviewer)}: sem recomendação neste HEAD"
        rows.append(f"&bull; {link} <span style='color:#9a9aa2'>{esc(i.title[:60])}</span><br>&nbsp;&nbsp;<b>{esc(i.risk)}</b> "
                    f"<span style='color:#9a9aa2'>{esc(i.reason[:90])}</span><br>&nbsp;&nbsp;HEAD {esc(i.head_sha[:7])} · CI {esc(i.ci_state)}"
                    f" · espera há {waited(i.waiting_s)}<br>&nbsp;&nbsp;<span style='color:#9a9aa2'>{rec}</span>")
    return f"{head} ({len(inbox.items)}){extra}{when}<br>" + "<br>".join(rows)


def p2s_strip_text(view, locks: bool = True, engines=None) -> tuple[str, str]:
    """Resumo das sessoes P2S NA PROPRIA barra (sem abrir o painel): (texto curto, tooltip com o detalhe)."""
    if view is None:
        return "Sessões ?", "sessões P2S: não coletado"
    if view.error:
        return "Sessões ?", f"sessões P2S indisponíveis: {view.error}"
    waiting = [r for r in view.sessions if r.waiting and r.state != "concluída"]
    text = f"Sessões {len(view.sessions)}" + (f" · {len(waiting)} esperando" if waiting else "")
    conflict = undeclared_sketchup(view, engines)                        # processo vivo sem lock: nunca "livres"
    held = list(view.locks) if locks else []
    if len(held) == 1:                                                   # locks livres: so no tooltip (a faixa e curta)
        text += f" · {held[0].name.removesuffix('.lock')[:10]}: {held[0].holder.split(' ')[0][:12]}"
    elif held:
        text += f" · {len(held)} locks"
    who = "V-Ray" if engines and not any(e.kind == "sketchup" for e in engines) else "SketchUp"   # nomeia quem está vivo
    if locks and conflict and engines is not None:
        text += f" · {who} sem lock"
    lines = [f"{r.name} — {r.state}" + (f" — esperando: {r.waiting}" if r.waiting else "") for r in view.sessions]
    if conflict:
        lines.append(f"{who}: {conflict}")
    elif not view.locks:
        lines.append("locks: livres")
    lines += [f"{lk.name}: {lk.holder} desde {lk.since.astimezone():%H:%M}" for lk in view.locks]    # o tooltip diz tudo
    tip = "\n".join([*lines, "clique na barra para ver o painel"])
    return text, tip


def p2s_html(view, q, now: dt.datetime | None = None, *, sessions: bool = True, locks: bool = True, prs: bool = True,
             timers: bool = True) -> str:
    """Sessoes P2S (CHECKPOINT.md), locks e PRs abertas por repo. So leitura; o que o arquivo nao declara aparece como tal."""
    gray, warn, ok, err = (COLORS[k] for k in (Level.GRAY, Level.YELLOW, Level.GREEN, Level.RED))
    n = now or dt.datetime.now(dt.timezone.utc)

    def ago(t: dt.datetime) -> str:
        return age_text(max(0, int((n - t).total_seconds())))
    out: list[str] = []
    if view is None:
        out = [f"<b>Sessões P2S</b> <span style='color:{gray}'>não coletado</span>"] if sessions or locks else []
    elif view.error:
        out = [f"<b>Sessões P2S</b> <span style='color:{err}'>indisponível: {esc(view.error)}</span>"] if sessions or locks else []
    else:
        if sessions:
            out.append(f"<b>Sessões P2S</b> {len(view.sessions)}")
            for r in view.sessions:
                wait = f"<br>&nbsp;&nbsp;&nbsp;<span style='color:{warn}'>esperando: {esc(r.waiting)}</span>" if r.waiting else ""
                age = f"· atualizado há {ago(r.updated)}" if timers else "·"
                out.append(f"&bull; <b>{esc(r.name)}</b> {esc(r.state)} <span style='color:{gray}'>{age}"
                           f"<br>&nbsp;&nbsp;&nbsp;{esc(r.title[:80])}</span>{wait}")
        if locks:
            held = {lk.name: lk for lk in view.locks}
            names = list(dict.fromkeys(["sketchup.lock", "gpu.lock", *held]))
            since = (lambda lk: f" há {ago(lk.since)}") if timers else (lambda lk: "")
            out.append("<b>Locks</b> " + " · ".join(
                f"{esc(k)}: <span style='color:{warn}'>{esc(held[k].holder)}{since(held[k])}</span>" if k in held
                else f"{esc(k)}: <span style='color:{ok}'>livre</span>" for k in names))
    if q is not None and prs:
        if q.error and not q.rows:
            out.append(f"<b>PRs por repo</b> <span style='color:{err}'>indisponível: {esc(q.error)}</span>")
        else:
            by: dict[str, int] = {}
            for r in q.rows:
                key = (r.repo or "?").split("/")[-1]
                by[key] = by.get(key, 0) + 1
            out.append("<b>PRs por repo</b> " + (" · ".join(f"{esc(k)} {v}" for k, v in sorted(by.items())) or "nenhuma aberta"))
    return "<br>".join(out)


BANNER_OK = "color:rgb(230,230,230);font-size:12px;background:rgb(22,48,34);border:1px solid rgb(61,160,100);border-radius:10px;padding:8px 8px 8px 30px"
BANNER_WAIT = "color:rgb(230,230,230);font-size:12px;background:rgb(42,37,22);border:1px solid rgb(90,74,31);border-radius:10px;padding:8px 8px 8px 30px"


def banner_style(inbox: Inbox) -> str:
    """Verde SÓ quando a leitura é boa e nada espera o Felipe; leitura indisponível ou pendência = âmbar (nunca verde por omissão)."""
    return BANNER_OK if inbox.state == "lido" and not inbox.items and not inbox.unreadable else BANNER_WAIT


def summary_html(view, q, now: dt.datetime | None = None, updated: dt.datetime | None = None) -> str:
    """Rodapé do painel: PRs por repo · Sessões totais (por estado declarado) · Última atualização. Ausente = "—" / "indisponível"."""
    n = now or dt.datetime.now(dt.timezone.utc)
    parts: list[str] = []
    if q is None or (q.error and not q.rows):
        parts.append("<b>PRs por repo:</b> indisponível")
    else:
        by: dict[str, int] = {}
        for r in q.rows:
            key = (r.repo or "?").split("/")[-1]
            by[key] = by.get(key, 0) + 1
        parts.append("<b>PRs por repo:</b> " + (" · ".join(f"{esc(k)} {v}" for k, v in sorted(by.items())) or "nenhuma aberta"))
    if view is None or view.error:
        parts.append("<b>Sessões totais:</b> —")
    else:
        rows = view.sessions
        groups = {"em curso": 0, "aguardando": 0, "bloqueada": 0, "concluída": 0}
        other = 0
        for r in rows:
            if r.state in groups:
                groups[r.state] += 1
            else:
                other += 1
        detail = [f"{groups['em curso']} em curso (declarado)", f"{groups['aguardando'] + groups['bloqueada']} aguardando",
                  f"{groups['concluída']} concluída(s)"] + ([f"{other} sem estado"] if other else [])
        parts.append(f"<b>Sessões totais:</b> {len(rows)} ({' · '.join(detail)})")
    when = (updated or n).astimezone().strftime("%H:%M:%S")
    parts.append(f"<b>Última atualização:</b> {when}")
    return "  &nbsp;|&nbsp;  ".join(parts)


def queue_html(q) -> str:
    """Fila de PRs: contagens por situacao, os que pedem acao com link e o erro explicito quando a leitura falha (nunca um 0 inventado)."""
    if q.error and not q.rows:
        return f"<b>PRs</b> <span style='color:#ff9a9b'>indisponível: {esc(q.error)}</span>"
    counts = q.counts()
    parts = []
    for key, (color, text) in QUEUE_LABEL.items():
        if key in counts:
            n = counts[key]
            parts.append(f"<span style='color:{color}'><b>{n} {text.format(s='s' if n != 1 else '')}</b></span>")
    stale = f" <span style='color:#ffc233'>(desatualizado desde {hhmm(q.synced)}; erro: {esc(q.error)})</span>" if q.error else ""
    head = f"<b>PRs</b> {len(q.rows)} abertos · " + " · ".join(parts) + stale
    acts = [r for r in q.rows if r.state in ("pronto", "corrigir", "conflito", "ci")][:6]
    def link(r) -> str:                                                           # so abre links https://github.com/
        name = f"{r.repo.split('/')[-1]}#{r.number}" if r.repo else f"#{r.number}"
        return f"<a href=\"{esc(r.url)}\" style='color:#8fb4ff'>{esc(name)}</a>" if r.url.startswith("https://github.com/") else esc(name)
    lines = [f"&bull; {link(r)} <span style='color:{QUEUE_LABEL[r.state][0]}'>{QUEUE_LABEL[r.state][1].format(s='')}</span> "
             f"<span style='color:#9a9aa2'>{esc(r.title[:44])}</span>" for r in acts]
    return head + ("<br>" + "<br>".join(lines) if lines else "")


def screen_bounds() -> list[geo.Rect]:
    """Monitor INTEIRO (inclui a area da barra de tarefas): a barra flutuante pode ficar sobre a barra de tarefas; so o painel respeita `screen_areas`."""
    out = []
    for s in QGuiApplication.screens():
        g = s.geometry()
        out.append(geo.Rect(g.left(), g.top(), g.width(), g.height()))
    return out


def raise_topmost(hwnd: int) -> None:
    """Reafirma HWND_TOPMOST sem ativar nem mover: a barra de tarefas do Windows volta para a frente das janelas 'sempre no topo' quando recebe clique."""
    if os.name != "nt" or QGuiApplication.platformName() == "offscreen":
        return
    import ctypes
    ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010 | 0x0200)   # NOMOVE|NOSIZE|NOACTIVATE|NOOWNERZORDER


TB_CSS = ("QPushButton{background:transparent;color:#cfcfd4;border:0;border-radius:4px;font-size:13px;padding:0}"
          "QPushButton:hover{background:#3a3a44}")
TB_CLOSE_CSS = TB_CSS + "QPushButton:hover{background:#c0392b;color:white}"


class TitleBar(QWidget):
    """Barra de titulo fixa do painel: arrasta o painel pelo botao esquerdo; sempre visivel (fica fora da area com rolagem)."""
    HEIGHT = 30

    def __init__(self, panel: "Details"):
        super().__init__()
        self.panel = panel
        self._off: QPoint | None = None
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 6, 0)
        lay.setSpacing(2)
        self.logo = QLabel()                                                    # logo do app no cabecalho do painel (REFERENCE-UI); sem o asset, so o texto
        pm = brand_cube(20, 3.0)
        if not pm.isNull():
            self.logo.setPixmap(pm)
            lay.addWidget(self.logo)
            lay.addSpacing(6)
        self.logo.setVisible(not pm.isNull())
        self.title = QLabel("P2S Studio")
        self.title.setStyleSheet("color:#f0f0f0;font-size:12px;font-weight:600")
        lay.addWidget(self.title)
        lay.addStretch(1)
        self.btn_min = self._btn("\u2014", "Recolher o painel (so a barra de titulo); a barra flutuante continua", panel.toggle_collapsed)
        self.btn_max = self._btn("\u25a1", "Restaurar / ajustar o tamanho ao conteudo", panel.restore_fit)
        self.btn_close = self._btn("\u2715", "Fechar SOMENTE o painel (a coleta da barra continua)", panel.close_panel, TB_CLOSE_CSS)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)

    def _btn(self, text: str, tip: str, fn: Callable[[], None], css: str = TB_CSS) -> QPushButton:
        b = QPushButton(text)
        b.setFixedSize(26, 22)
        b.setToolTip(tip)
        b.setStyleSheet(css)
        b.setCursor(Qt.CursorShape.ArrowCursor)
        b.clicked.connect(lambda _=False: fn())
        return b

    def mousePressEvent(self, e) -> None:                                       # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._off = e.globalPosition().toPoint() - self.panel.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:                                        # noqa: N802
        if self._off is not None and not self.panel.bar.settings.locked and e.buttons() & Qt.MouseButton.LeftButton:   # travada: nao arrasta
            self.panel.move_to(e.globalPosition().toPoint() - self._off, user=True)

    def mouseReleaseEvent(self, e) -> None:                                     # noqa: N802
        self._off = None


class Details(QWidget):
    WIDTH = 900                                                  # duas colunas (sessões | cards), como na referência
    FULL_WIDTH = 1180

    def __init__(self, bar: "Bar"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setWindowTitle("P2S Studio")
        self.setProperty("p2s_theme_exempt", True)                               # painel flutuante: fundo escuro fixo como a referencia, em qualquer tema
        self.setPalette(theme_palette(catalog.get(catalog.DEFAULT)))
        self.bar = bar
        self.user_moved = False                                  # depois que o usuario move o painel, ele NAO segue mais a barra
        self.collapsed = False
        self.full_mode = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedWidth(self.WIDTH)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.titlebar = TitleBar(self)
        outer.addWidget(self.titlebar)
        # corpo com rolagem interna (a barra de titulo e o rodape ficam fixos e sempre acessiveis)
        self.body = QWidget()
        lay = QVBoxLayout(self.body)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(2)
        self.pin_warning = QLabel()                                              # agent-runtime instalado != fixado no pyproject
        self.pin_warning.setWordWrap(True)
        self.pin_warning.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)   # o comando pode ser copiado
        self.pin_warning.setStyleSheet("color:#ffd0d0;font-size:11px;background:#3a1717;border:1px solid #7a2a2a;border-radius:8px;padding:6px")
        self.pin_warning.setVisible(False)
        lay.addWidget(self.pin_warning)
        self.stalled_note = QLabel()                                             # coleta parada: antes de tudo, porque muda tudo abaixo
        self.stalled_note.setWordWrap(True)
        self.stalled_note.setStyleSheet("color: rgb(255,194,51); font-size: 12px; font-weight: 600; padding: 6px;")
        self.stalled_note.setVisible(False)
        lay.addWidget(self.stalled_note)
        self.human = QLabel()                                                    # "Precisa de você": primeira coisa do painel
        self.human.setTextFormat(Qt.TextFormat.RichText)
        self.human.setWordWrap(True)
        self.human.setOpenExternalLinks(True)
        self.human.setStyleSheet("color:#e6e6e6;font-size:11px;background:#2a2516;border:1px solid #5a4a1f;border-radius:8px;padding:6px 6px 6px 28px")
        self.human.icon = TitleIcon("check", self.human, 8)                         # visto do banner (referencia); o texto ganha recuo a esquerda
        lay.addWidget(self.human)
        self.sessions_panel = SessionsPanel(self.body)                          # cards por estado (MC-R07)
        lay.addWidget(self.sessions_panel)
        self.resources_card = QFrame(self.body)                                 # card com moldura como os demais
        self.resources_card.setObjectName("card")
        self.resources_card.setStyleSheet(CARD_CSS)
        rc = QVBoxLayout(self.resources_card)
        rc.setContentsMargins(12, 10, 12, 10)
        rc.setSpacing(6)
        self.resources_title = card_title("Uso de recursos (atual)", self.resources_card, "usage")
        rc.addWidget(self.resources_title)
        self.resources_panel = ResourcesPanel(self.resources_card)              # medidores reais (MC-R16)
        rc.addWidget(self.resources_panel)
        lay.addWidget(self.resources_card)
        self.agents, self.backlog = QLabel(), QLabel()
        for w in (self.agents, self.backlog):
            w.setTextFormat(Qt.TextFormat.RichText)
            w.setWordWrap(True)
            w.setMargin(0)
            w.setStyleSheet("color:#e6e6e6;font-size:11px")
            lay.addWidget(w)
        self.legend = QLabel(f"{dot(Level.GREEN)} conectado &middot; {dot(Level.GRAY)} desconectado / sem integração &middot; {dot(Level.YELLOW)} atenção &middot; "
                             f"{dot(Level.RED)} erro &middot; logo animado = trabalhando")
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setWordWrap(True)
        self.legend.setStyleSheet("color:#8f8f98;font-size:10px;padding:2px 0 4px 0")
        lay.insertWidget(2, self.legend)                                         # logo abaixo da lista de agentes
        self.queue = QLabel()
        self.queue.setTextFormat(Qt.TextFormat.RichText)
        self.queue.setWordWrap(True)
        self.queue.setOpenExternalLinks(True)                    # links dos PRs abrem no navegador
        self.backlog.setOpenExternalLinks(True)                  # link do Project selecionado
        self.backlog.setTextFormat(Qt.TextFormat.RichText)
        self.queue.setStyleSheet("color:#e6e6e6;font-size:11px;padding:4px 0")
        lay.addWidget(self.queue)
        self.p2s = QLabel()                                                      # sessoes P2S + locks + PRs por repo (so leitura)
        self.p2s.setTextFormat(Qt.TextFormat.RichText)
        self.p2s.setWordWrap(True)
        self.p2s.setStyleSheet(self.queue.styleSheet())
        self.p2s.setVisible(False)                                               # texto de sessoes/locks/PRs substituido por componentes
        self.roles_card = RolesCard(self.body)                                   # "Agentes & papeis" (declarado em agent_roles.json)
        self.roles_card.set_roles(load_roles(), make_logo=self._role_logo)
        lay.insertWidget(lay.indexOf(self.human) + 1, self.roles_card)
        self.locks_card = LocksCard(self.body)                                   # "Recursos e locks" (selo livre/ocupado)
        lay.insertWidget(lay.indexOf(self.human) + 1, self.locks_card)
        self.queues_card = QueuesCard(self.body)                                 # "Filas" (EventStore + arbitro de GPU, MC-15)
        self.queues_card.set_queues(None)
        lay.insertWidget(lay.indexOf(self.locks_card) + 1, self.queues_card)
        self.summary = QLabel()                                                  # PRs por repo · Sessões totais · Última atualização
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color:rgb(207,211,218);font-size:11px;background:rgb(30,30,36);border:1px solid rgb(58,58,66);border-radius:8px;padding:6px 8px")
        lay.addWidget(self.summary)
        left, right = QVBoxLayout(), QVBoxLayout()                               # coluna esquerda: sessões; direita: cards de contexto
        left.setSpacing(4)
        right.setSpacing(8)
        for w in (self.sessions_panel, self.roles_card, self.locks_card, self.queues_card, self.resources_card):
            lay.removeWidget(w)
        left.addWidget(self.sessions_panel)
        left.addStretch(1)
        for w in (self.roles_card, self.locks_card, self.queues_card, self.resources_card):
            right.addWidget(w)
        right.addStretch(1)
        self.columns = QHBoxLayout()
        self.columns.setSpacing(12)
        self.columns.addLayout(left, 3)
        self.columns.addLayout(right, 2)
        lay.insertLayout(lay.indexOf(self.human) + 1, self.columns)
        self.overview = QLabel("Event Store: indisponível · mensagens: indisponíveis")
        self.overview.setWordWrap(True)
        self.overview.setStyleSheet("color:#9facba;font-size:11px;padding:6px 2px")
        lay.addWidget(self.overview)
        self.operations = OperationsView(self.body)
        self.operations.approve_button.clicked.connect(bar.action_approve)
        self.operations.setVisible(False)
        lay.addWidget(self.operations)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent}QScrollArea>QWidget>QWidget{background:transparent}"
                                  "QScrollArea QLabel{color:rgb(230,230,230)}"        # a folha de estilo reseta a paleta do corpo: texto claro explicito
                                  "QScrollBar:vertical{background:transparent;width:8px;margin:2px 1px}"          # rolagem fina, so o polegar
                                  "QScrollBar::handle:vertical{background:rgba(255,255,255,60);border-radius:3px;min-height:28px}"
                                  "QScrollBar::handle:vertical:hover{background:rgba(255,255,255,120)}"
                                  "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}"
                                  "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent}")
        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll, 1)
        self.footer = QWidget()
        flay = QVBoxLayout(self.footer)
        flay.setContentsMargins(12, 2, 12, 9)
        flay.setSpacing(3)
        self.status = QLabel("pronto")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#9a9aa2;font-size:11px")
        flay.addWidget(self.status)
        grid = QGridLayout()
        grid.setSpacing(4)
        self.buttons: dict[str, QPushButton] = {}
        specs = [("repo", "Org GitHub", bar.action_repo), ("project", f"Project #{ctl._TARGETS.project}", bar.action_project),
                 ("diag", "Copiar diagnóstico", bar.action_copy_diag), ("refresh", "Atualizar", bar.action_refresh),
                 ("cockpit", "Cockpit ACP", bar.action_cockpit)]
        glyphs = {"repo": "branch", "project": "layers", "diag": "copy", "refresh": "refresh", "cockpit": "pulse"}
        for i, (key, text, fn) in enumerate(specs):
            b = QPushButton(text)
            b.setIcon(glyph_icon(glyphs[key]))
            b.setStyleSheet(BTN_CSS)
            b.clicked.connect(lambda _=False, f=fn: f())
            self.buttons[key] = b
            grid.addWidget(b, 0, i)                                              # rodape baixo: uma linha so, os 6 botoes lado a lado
        self.mode_button = QPushButton("Central completa  ↗")
        self.mode_button.setStyleSheet(BTN_CSS)
        self.mode_button.clicked.connect(self.toggle_full_mode)
        grid.addWidget(self.mode_button, 0, len(specs))
        flay.addLayout(grid)
        self._footer_grid = grid
        self._footer_cols = 0
        outer.addWidget(self.footer)
        QShortcut(QKeySequence("Esc"), self, activated=self.close_panel)       # Esc recolhe (fecha o painel; NAO encerra a barra)
        self._last_use = time.monotonic()
        self.idle_timer = QTimer(self)                                           # recolhe sozinho (MC-R20): so ligado com o painel aberto
        self.idle_timer.setInterval(2000)
        self.idle_timer.timeout.connect(self._auto_collapse)

    def apply_prefs(self) -> None:
        p = self.bar._prefs()
        self.sessions_panel.setVisible(p.show["sessions"])
        self.resources_card.setVisible(p.show["resources"])
        self.queue.setVisible(p.show["prs"])
        self.queues_card.setVisible(p.show["locks"])                             # filas = disputa de recurso, junto dos locks
        self.locks_card.setVisible(p.show["locks"])                              # sessoes = cards, PRs/sessoes = rodape
        self.summary.setVisible(p.show["sessions"] or p.show["prs"])
        for w in (self.agents, self.legend, self.roles_card):
            w.setVisible(p.show["agents"])
        self.sessions_panel.show_done = p.show["done"]
        snap0 = getattr(self.bar, "snap", None)
        if snap0 is not None:
            self.locks_card.set_locks(snap0.p2s, engines=snap0.engines)
        self.sessions_panel.show_timers = p.show["timers"]
        snap = getattr(self.bar, "snap", None)
        if snap is not None:
            self.sessions_panel.set_views(views_from_p2s(snap.p2s, heartbeats=getattr(snap, "heartbeats", None)))
        self.set_stalled(self.bar.stalled_text())
        self._sync_idle_timer()
        self.fit()

    def _sync_idle_timer(self) -> None:
        on = self.isVisible() and self.bar._prefs().auto_collapse_s > 0
        if on and not self.idle_timer.isActive():
            self._last_use = time.monotonic()
            self.idle_timer.start()
        elif not on and self.idle_timer.isActive():
            self.idle_timer.stop()

    def _auto_collapse(self, now: float | None = None) -> None:
        """Fecha o painel depois de N s sem uso (mouse em cima ou janela ativa contam como uso)."""
        t = time.monotonic() if now is None else now
        limit = self.bar._prefs().auto_collapse_s
        if not self.isVisible() or limit <= 0:
            self._sync_idle_timer()
            return
        if self.underMouse() or self.isActiveWindow():
            self._last_use = t
        elif t - self._last_use >= limit:
            self.close_panel()

    # ----------------------------------------------------------------------------------------------- janela / limites
    def keyPressEvent(self, e) -> None:                                         # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.close_panel()
        else:
            super().keyPressEvent(e)

    def contextMenuEvent(self, e) -> None:                                      # noqa: N802
        m = QMenu(self)
        m.addAction("Fechar painel", self.close_panel)
        m.addAction("Recolher / restaurar", self.toggle_collapsed)
        m.addSeparator()
        m.addAction("Encerrar barra", self.bar.close_app)
        m.exec(e.globalPos())

    def area(self) -> geo.Rect:
        return geo.pick_screen(screen_areas(), self.x(), self.y(), self.width(), self.height())

    def clamp(self) -> None:
        nx, ny = geo.clamp_window(self.x(), self.y(), self.width(), self.height(), self.area())
        if (nx, ny) != (self.x(), self.y()):
            self.move(nx, ny)

    def move_to(self, pos: QPoint, user: bool = False) -> None:
        """Move (limitado ao monitor onde fica). `user=True`: a partir daqui o painel e independente da barra."""
        if user:
            self.user_moved = True
        area = geo.pick_screen(screen_areas(), pos.x(), pos.y(), self.width(), self.height())
        x, y = geo.clamp_window(pos.x(), pos.y(), self.width(), self.height(), area)
        self.move(x, y)

    def place_near_bar(self) -> None:
        if self.user_moved:
            self.clamp()
            return
        b = self.bar
        x, y = geo.place_below(b.x(), b.y(), b.height(), self.width(), self.height(), screen_areas())
        self.move(x, y)

    def _layout_footer(self) -> None:
        """Uma linha de 6 botoes no painel largo; em monitor estreito (botao nao encolhe abaixo do hint) quebra em 3 colunas."""
        cols = 6 if self.target_width() >= 820 else 3
        if cols == self._footer_cols:
            return
        self._footer_cols = cols
        widgets = [*self.buttons.values(), self.mode_button]
        for w in widgets:
            self._footer_grid.removeWidget(w)
        for i, w in enumerate(widgets):
            self._footer_grid.addWidget(w, i // cols, i % cols)

    def target_width(self) -> int:
        """Largura do modo atual, limitada à área útil do monitor (duas colunas pedem ~900 px; telas estreitas encolhem)."""
        want = self.FULL_WIDTH if self.full_mode else self.WIDTH
        return max(360, min(want, int(self.area().width) - 2 * SCREEN_MARGIN))

    def fit(self) -> None:
        """Altura = conteudo, limitada a area util do monitor; o excedente rola por dentro (titulo e botoes continuam visiveis)."""
        self.setFixedWidth(self.target_width())                                  # nunca mais largo que o monitor
        self._layout_footer()
        if self.collapsed:
            self.setFixedHeight(TitleBar.HEIGHT)
            return
        lay = self.body.layout()
        inner_w = self.width() - 24
        body_h = lay.totalHeightForWidth(inner_w) if lay.hasHeightForWidth() else lay.sizeHint().height()
        desired = TitleBar.HEIGHT + body_h + 12 + self.footer.sizeHint().height()
        if not self.full_mode:
            desired = min(desired, 640)
        self.setFixedHeight(geo.fit_height(desired, self.area()))
        self.clamp()

    def toggle_collapsed(self) -> None:
        self.collapsed = not self.collapsed
        self.scroll.setVisible(not self.collapsed)
        self.footer.setVisible(not self.collapsed)
        self.fit()
        self.clamp()

    def restore_fit(self) -> None:
        """'□': se recolhido, restaura; senao reajusta ao conteudo e volta a posicionar na tela."""
        if self.collapsed:
            self.toggle_collapsed()
        else:
            self.fit()
            self.clamp()

    def close_panel(self) -> None:
        """Fecha SOMENTE o painel. Nao toca na coleta da barra."""
        self.hide()
        self._sync_idle_timer()

    def toggle_full_mode(self) -> None:
        """Expanded and full are views of this same panel and collector."""
        self.full_mode = not self.full_mode
        self.setFixedWidth(self.target_width())
        self.operations.setVisible(self.full_mode)
        self.backlog.setVisible(not self.full_mode)
        self.mode_button.setText("Painel expandido  ↙" if self.full_mode else "Central completa  ↗")
        title = "P2S Studio · Central completa" if self.full_mode else "P2S Studio"
        if self.bar.snap and self.bar.snap.observation.source == "demonstração":
            title += " · DEMONSTRAÇÃO"
        self.titlebar.title.setText(title)
        self.fit()
        self.place_near_bar()

    def open_panel(self) -> None:
        self.fit()
        self.place_near_bar()
        self.show()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.setStartValue(0.35)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.start()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._sync_idle_timer()

    def paintEvent(self, _e) -> None:                                           # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(22, 22, 26, 238))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(self.rect(), 14, 14)

    @staticmethod
    def _role_logo(name: str):
        """Logo do agente para o card Agentes & papeis (o mesmo desenho/PNG do dono da barra); papel sem logo conhecido = None."""
        if name not in LOGO_PAINTERS and custom_logo(name) is None:
            return None
        icon = StatusIcon(name, seal=False)
        icon.set_px(22)
        return icon

    def set_status(self, ok: bool, text: str) -> None:
        color = "#3ddc84" if ok else "#ff6b6d"
        self.status.setText(f'<span style="color:{color}">{"&#10003;" if ok else "&#10007;"}</span> {esc(text)}  <span style="color:#6d6d75">{dt.datetime.now():%H:%M:%S}</span>')
        self.status.setTextFormat(Qt.TextFormat.RichText)

    def update_snapshot(self, s: Snapshot) -> None:
        inbox = getattr(self.bar, "inbox", None) or human_inbox(s.approvals)
        self.human.setText(inbox_html(inbox))
        self.human.setStyleSheet(banner_style(inbox))
        self.human.icon.setVisible(banner_style(inbox) == BANNER_OK)                # visto so no estado verde: pendencia/indisponivel nao sugere "tudo certo"
        rows = []
        for a in s.agents():
            pid = f" <span style='color:#8a8f98'>pid {a.pid}</span>" if a.pid else ""
            rows.append(f"{dot(a.level, a.name)} <b>{a.name}</b> {esc(a.label)}{pid}<br><span style='color:#8f8f98'>&nbsp;&nbsp;&nbsp;{esc(a.detail)}</span>")
        self.agents.setText("<br>".join(rows))
        self.queue.setText(queue_html(s.pr_queue))
        self.locks_card.set_locks(s.p2s, engines=s.engines)
        self.queues_card.set_queues(getattr(s, "queues", None))
        read = dt.datetime.fromtimestamp(self.bar._read_wall, dt.timezone.utc)      # hora da leitura, não a do redesenho
        self.summary.setText(summary_html(s.p2s, s.pr_queue, updated=read))
        self.sessions_panel.error = getattr(s.p2s, "error", None) or ""                            # lista vazia por falha não é "nenhuma sessão"
        self.sessions_panel.set_views(views_from_p2s(s.p2s, heartbeats=getattr(s, "heartbeats", None)))
        self.resources_panel.set_resources(getattr(s, "host", None), getattr(s, "gpu", None), time.monotonic())
        self.backlog.setText(board_html(s.board))
        obs = s.observation
        if obs.source == "demonstração":
            self.titlebar.title.setText(("P2S Studio · Central completa" if self.full_mode else "P2S Studio") + " · DEMONSTRAÇÃO")
        else:
            self.titlebar.title.setText("P2S Studio · Central completa" if self.full_mode else "P2S Studio")
        if obs.source in ("lido", "demonstração"):
            counts = " · ".join(f"{k} {obs.counts.get(k, 0)}" for k in ("PENDING", "RUNNING", "DLQ"))
            age = "sem eventos" if obs.last_event_age_s is None else f"último evento há {age_text(obs.last_event_age_s)}"
            self.overview.setText(f"<b>Event Store · {esc(obs.source.upper())}</b>  {counts} · outbox {obs.outbox_pending}"
                                  f"<br><span style='color:#8f8f98'>{esc(obs.db_path)} · schema {esc(obs.schema_version or '?')} · {age}"
                                  f" · lido não comprova produção</span>"
                                  f"<br>{esc(obs.messages_status)}")
        else:
            self.overview.setText(f"<b>Event Store · INDISPONÍVEL</b>  {esc(obs.reason)}"
                                  f"<br>{esc(obs.messages_status)}")
        self.operations.update_observation(obs)
        self.operations.update_runs(s.runs)
        self.operations.update_benchmark(s.benchmark)
        self.operations.update_approvals(s.approvals, observe_only=os.environ.get("AGENT_BAR_OBSERVE_ONLY") == "1")
        self.set_stalled(self.bar.stalled_text())                                # abrir o painel não faz o dado velho parecer novo
        self.fit()

    def set_stalled(self, text: str) -> None:
        """Com a coleta parada: aviso no topo, sessões ativas como telemetria vencida, recursos sem número de agora."""
        self.stalled_note.setText(f"{text.capitalize()}: tudo abaixo é a última leitura." if text else "")
        self.stalled_note.setVisible(bool(text))
        s = self.bar.snap
        if not text or s is None:
            return
        views = views_from_p2s(s.p2s, heartbeats=getattr(s, "heartbeats", None))
        self.sessions_panel.set_views([stalled_view(v) for v in views], self.bar._read_wall)   # cronômetro parado na leitura
        self.resources_panel.set_resources(None, None, time.monotonic())
        self.locks_card.set_locks(None)                                          # lock e fila de antes não valem como estado de agora
        self.queues_card.set_queues(None)
        self.fit()


class Bar(QWidget):
    result = Signal(bool, str)

    monotonic = staticmethod(time.monotonic)                                     # idade da última coleta (injetável)
    wall = staticmethod(time.time)                                              # relógio (os testes trocam)

    def __init__(self, settings: cfg.Settings, core: AppCore | None = None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        own_core = core is None
        self.core = core or AppCore(settings)                                    # UX-01: coleta, bandeja, aviso e saída são do núcleo
        self.setWindowTitle("P2S Studio")
        self.settings = settings
        self.setProperty("p2s_theme_exempt", True)                               # o fundo e escuro e fixo: o tema claro nao pode pintar texto escuro nele
        pal = self.palette()
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
            pal.setColor(role, QColor(230, 230, 230))
        self.setPalette(pal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowOpacity(settings.opacity)
        self.setMouseTracking(True)                                               # cursor de borda sem botao apertado
        self._resize = None
        self.resize(BAR_W, BAR_H)
        self.labels: dict[str, QLabel] = {}
        self.icons: dict[str, StatusIcon] = {}
        self.clocks: dict[str, QLabel] = {}
        self._executed: dict[str, str] = {}                                      # estado MEDIDO por agente (card Agentes & papeis)
        self.run_since: dict[str, float] = {}                                    # desde quando a barra ve o agente girando
        self.engine_chips: dict[str, EngineChip] = {}
        self.session_chips: dict[str, SessionChip] = {}
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, BAR_PAD_V, 18, BAR_PAD_V)
        lay.setSpacing(14)
        self.brand = BrandBlock()                                                # marca do produto (asset local), antes dos agentes
        lay.addWidget(self.brand)
        self.stale_note = QLabel()                                               # "coleta parada há X": nunca é cortado por largura
        self.stale_note.setStyleSheet("color: rgb(255,194,51); font-size: 12px; font-weight: 600;")
        self.stale_note.setToolTip("A coleta parou de responder. O que está na barra é a última leitura.")
        self.stale_note.setVisible(False)
        lay.addWidget(self.stale_note)
        self.agent_boxes: dict[str, QWidget] = {}
        self.sublabels: dict[str, QLabel] = {}
        self._agent_state: dict[str, Activity] = {}                              # para o corte de largura: o parado cede primeiro
        self._local_live: dict[str, bool] = {}                                   # Ollama/Codex: conexao real vista no ultimo snapshot
        for name in ("Claude", "GitHub", *LOCAL_AGENTS):
            icon = StatusIcon(name)
            lb = QLabel(name)
            lb.setStyleSheet("color:#f0f0f0;font-size:13px;font-weight:600")
            self.icons[name], self.labels[name] = icon, lb
            clock = QLabel()                                                     # cronometro sob o anel (so enquanto gira)
            clock.setStyleSheet(TIMER_CSS)
            clock.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            clock.setVisible(False)
            self.clocks[name] = clock
            col_ = QVBoxLayout()
            col_.setSpacing(0)
            col_.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
            col_.addWidget(clock)
            chip = QHBoxLayout()
            chip.setSpacing(5)
            chip.addLayout(col_)
            sub = QLabel()                                                       # "2 ativos" / "ocioso" / "sem leitura" (dado real)
            sub.setStyleSheet("color: rgb(154,165,181); font-size: 11px;")
            sub.setTextFormat(Qt.TextFormat.PlainText)
            self.sublabels[name] = sub
            txt = QVBoxLayout()
            txt.setSpacing(0)
            txt.addStretch()                                                     # nome e estado juntos, no meio da barra
            txt.addWidget(lb)
            txt.addWidget(sub)
            txt.addStretch()
            chip.addLayout(txt)
            if name in LOCAL_AGENTS:                                             # so aparecem quando o snapshot tem leitura real
                box = QWidget()
                chip.setContentsMargins(0, 0, 0, 0)
                box.setLayout(chip)
                box.setVisible(False)
                self.agent_boxes[name] = box
                lay.addWidget(box)
            else:
                lay.addLayout(chip)
        self.sep_agents = _group_sep(self)                                        # separadores discretos entre os grupos
        lay.addWidget(self.sep_agents)
        self.pr = QLabel("PRs -")
        self.pr.setStyleSheet("color:#bdbdc4;font-size:12px")
        lay.addWidget(self.pr)
        self.p2s_chip = QLabel("Sessões -")                                      # sessoes P2S visiveis sem abrir o painel
        self.p2s_chip.setStyleSheet(self.pr.styleSheet())
        self.p2s_chip.setTextFormat(Qt.TextFormat.PlainText)                     # texto vem de arquivo: nunca rich text
        lay.addWidget(self.p2s_chip)
        mid = QVBoxLayout()                                                      # REFERENCE-UI: duas linhas — sessoes em cima, executores embaixo
        mid.setSpacing(3)
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        row1.setSpacing(6)
        row2.setSpacing(8)
        self.sessions_box = QHBoxLayout()                                        # chips das sessoes P2S ativas (MC-R06)
        self.sessions_box.setSpacing(6)
        row1.addLayout(self.sessions_box)
        self.sessions_more = QLabel()                                            # "+N" quando ha mais sessoes que cabem
        self.sessions_more.setStyleSheet(self.pr.styleSheet())
        self.sessions_more.setVisible(False)
        row1.addWidget(self.sessions_more)
        self.resources = ResourceStack()                                         # CPU/GPU/VRAM/RAM/Locks reais, empilhados (MC-R16)
        self.resources.setVisible(False)
        self.engines_box = QHBoxLayout()                                         # execucoes do motor (SketchUp, V-Ray, ...)
        self.engines_box.setSpacing(8)
        row2.addLayout(self.engines_box)
        self.engines_more = QLabel()                                             # "+N" quando ha mais execucoes que cabem
        self.engines_more.setStyleSheet(self.pr.styleSheet())
        self.engines_more.setVisible(False)
        row2.addWidget(self.engines_more)
        row1.addStretch()
        row2.addStretch()
        mid.addStretch()
        mid.addLayout(row1)
        mid.addLayout(row2)
        mid.addStretch()
        lay.addLayout(mid)
        self.sep_res = _group_sep(self)
        lay.addWidget(self.sep_res)
        self.workflow = WorkflowBlock()                                          # workflow em destaque: nome, barra medida e etapa
        self.workflow.setVisible(False)
        lay.addWidget(self.workflow)
        lay.addWidget(self.resources)
        self.shed_more = QLabel()                                                # "+N": grupos omitidos por falta de largura (tooltip diz quais)
        self.shed_more.setStyleSheet(self.pr.styleSheet())
        self.shed_more.setVisible(False)
        lay.addWidget(self.shed_more)
        self.human_badge = QLabel()                                              # contador "para voce" (decisao humana pendente)
        self.human_badge.setVisible(False)
        lay.addWidget(self.human_badge)
        self.inbox: Inbox | None = None
        self.cockpit_btn = QPushButton("Cockpit")                                 # abre o cockpit ACP (chat, fluxos, revisao visual)
        self.cockpit_btn.setFixedHeight(28)
        self.cockpit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cockpit_btn.setStyleSheet("QPushButton{background:#2a2a30;color:#e6e6e6;border:0;border-radius:14px;font-size:12px;padding:0 12px}"
                                       "QPushButton:hover{background:#3a3a44}")
        self.cockpit_btn.setToolTip("Abrir o cockpit ACP")
        self.cockpit_btn.clicked.connect(lambda _=False: self.action_cockpit())
        lay.addWidget(self.cockpit_btn)
        self.gear = QLabel("&#9881;")
        self.gear.setTextFormat(Qt.TextFormat.RichText)
        self.gear.setStyleSheet("color:#bdbdc4;font-size:17px")
        lay.addWidget(self.gear)
        self.snap: Snapshot | None = None
        self._read_at, self._read_wall = self.monotonic(), self.wall()           # quando a última leitura chegou
        self._stalled = False
        self._strip = self._featured = None                                      # última faixa de recursos e último destaque
        self._drag: QPoint | None = None
        self._moved = False
        for w in self.findChildren(QLabel):                                      # cursor de borda tambem sobre os filhos
            w.setMouseTracking(True)
        self._levels: dict[str, Level] = {}
        self.anim_timer = QTimer(self)                                               # anima os logos so enquanto alguem trabalha
        self.anim_timer.setInterval(90)
        self.anim_timer.timeout.connect(self._tick_animation)
        self.clock_timer = QTimer(self)                                              # cronometros: so texto, nenhuma coleta
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self._tick_clocks)
        self.stale_timer = QTimer(self)                                              # so marca STALE; nao coleta nada
        self.stale_timer.setInterval(5000)
        self.stale_timer.timeout.connect(self._check_stale)
        self.stale_timer.start()
        self._refresh_pending: float | None = None
        self.tray = self.core.tray                                                   # vistas do núcleo (sem dono aqui)
        self.notifier = self.core.notifier
        self.worker = self.core.worker
        self.details = Details(self)
        self.set_runtime_pin(self.core.runtime_pin)
        self.worker.snapshot.connect(self.on_snapshot)
        self.result.connect(self.details.set_status)
        self._place()
        self.topmost_timer = QTimer(self)                                           # a barra de tarefas retoma o topo ao ser clicada: a barra o reafirma sem roubar o foco
        self.topmost_timer.setInterval(500)
        self.topmost_timer.timeout.connect(self._keep_on_top)
        self.topmost_timer.start()
        self.apply_prefs()
        if own_core:                                                                # barra criada sozinha (testes, compatibilidade)
            self.core.start()

    # ---------------------------------------------------------------------------------------- modos e personalizacao (MC-R20)
    def _prefs(self) -> "lp.Prefs":
        return lp.effective(self.settings)

    # Falta de largura (MC-R21): do que menos importa para o que mais importa. O parado cede antes do vivo: texto da marca e
    # agente ocioso saem antes de sessao, executor e progresso de render. O bloco de progresso sai antes das duas pilulas:
    # elas dividem uma coluna, entao tirar so a sessao pode nao liberar largura nenhuma.
    WIDTH_STEPS = ("badge", "brand", "prs", "strip", "idle", "spacing", "extra", "idle_agents", "logo", "resources",
                   "short_flow", "one_chip", "progress", "sessions", "executors", "short_note")
    LIVE_STEPS = ("short_flow", "one_chip", "progress", "sessions", "executors")     # escondem ou encurtam o vivo
    SHED_ORDER = ("prs", "strip", "resources", "progress", "sessions", "executors")  # grupos que viram "+N"; o resto so encurta
    SHED_NAMES = {"prs": "PRs", "strip": "resumo de sessões", "resources": "recursos", "progress": "progresso do workflow",
                  "sessions": "sessões", "executors": "executores"}

    def _shown(self) -> dict[str, bool]:
        """O que aparece AGORA: as preferencias menos o que foi omitido por falta de largura (MC-R21), sem mexer nas preferencias."""
        shed = getattr(self, "_shed", ())
        return {k: v and k not in shed for k, v in self._prefs().show.items()}

    def apply_prefs(self) -> None:
        """Aplica modo/visibilidade/tamanho de icone/opacidade/trava. Minimizada: so o icone, qualquer que seja o modo."""
        p, mini = self._prefs(), self.settings.minimized
        shown = self._shown()
        self.setWindowOpacity(p.opacity)
        for icon in self.icons.values():
            icon.set_px(p.icon_px)
        for w in (*self.labels.values(), *self.sublabels.values(), *self.icons.values()):
            w.setVisible(not mini and p.show["agents"])
        self.pr.setVisible(not mini and shown["prs"])
        self.brand.setVisible(not mini)
        for name, box in self.agent_boxes.items():                               # segue minimizar e a preferencia "agentes"
            box.setVisible(self._local_live.get(name, False) and not mini and shown["agents"])
        self.p2s_chip.setVisible(not mini and shown["sessions"])
        for w in (self.cockpit_btn, self.gear):
            w.setVisible(not mini)
        for c in self.engine_chips.values():
            c.show_timer = p.show["timers"]
        if self.snap is not None:
            self._apply_resources(self.snap)
            self._apply_sessions(self.snap.p2s, getattr(self.snap, "heartbeats", None))
        self._layout_sessions()
        self._layout_engines()
        self._tick_clocks()
        self.details.apply_prefs()
        self._fit_width()
        if self._stalled:
            self._show_stalled()

    def set_mode(self, mode: str) -> None:
        lp.set_mode(self.settings, mode, seed=True)
        cfg.save(self.settings)
        self.apply_prefs()

    def set_show(self, key: str, on: bool) -> None:
        lp.toggle_show(self.settings, key, on)
        cfg.save(self.settings)
        self.apply_prefs()

    def set_locked(self, on: bool) -> None:
        self.settings.locked = on
        cfg.save(self.settings)

    def set_icon_px(self, px: int) -> None:
        self.settings.icon_px = px
        cfg.save(self.settings)
        self.apply_prefs()

    def set_opacity(self, value: float) -> None:
        self.settings.opacity = value
        cfg.save(self.settings)
        self.apply_prefs()

    def set_auto_collapse(self, seconds: int) -> None:
        self.settings.auto_collapse_s = seconds
        cfg.save(self.settings)
        self.details.apply_prefs()

    # -------------------------------------------------------------------------------------------------- posicao/pintura
    def _place(self) -> None:
        if self.settings.x is not None and self.settings.y is not None:
            self.move(self._clamped(QPoint(self.settings.x, self.settings.y)))      # sobre a barra de tarefas e permitido; fora do monitor (layout mudou) volta para dentro
        else:
            g = QGuiApplication.primaryScreen().availableGeometry()
            self.move(g.right() - self.width() - 24, g.top() + 24)
        self._restore_screen_layout()
        self._fit_width()                                                            # a largura foi calculada em outro monitor: refaz neste (sem vazar da tela)
        for screen in QGuiApplication.screens():                                     # monitor/resolucao mudou: a barra nunca fica fora da tela
            screen.geometryChanged.connect(lambda *_: self._reclamp())

    def _restore_screen_layout(self) -> None:
        """Na partida, o monitor onde a barra caiu devolve a posicao e a largura que o Felipe deu a ELE (MC-R19)."""
        key = self._screen_key()
        saved = self.settings.screen_layouts.get(key) if key else None
        if saved is None:
            return
        self.settings.bar_w = saved["w"]
        self.move(self._clamped(QPoint(saved["x"], saved["y"])))
        self._fit_width()

    def _reclamp(self) -> None:
        self._fit_width()
        self.move(self._clamped(self.pos()))
        self._sync_details()

    def _covered_by_cockpit(self) -> bool:
        win = self.core.cockpit
        return (win is not None and win.isVisible() and win.isActiveWindow()
                and win.frameGeometry().intersects(self.frameGeometry()))

    def _keep_on_top(self) -> None:
        """UX-03: com a barra ligada, ela não fica por cima do Cockpit aberto. Enquanto o Cockpit é a janela ativa e
        ocupa o lugar dela, a barra se recolhe; volta sozinha quando o Felipe vai para outra janela."""
        if self._covered_by_cockpit():
            if self.isVisible():
                self._yielded_to_cockpit = True
                self.details.hide()
                self.hide()
            return
        if getattr(self, "_yielded_to_cockpit", False):
            self._yielded_to_cockpit = False
            if self.settings.bar_enabled:
                self.show()
        raise_topmost(int(self.winId()))
        if self.details.isVisible():
            raise_topmost(int(self.details.winId()))

    def paintEvent(self, _e) -> None:                                           # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(20, 20, 24, 225))
        p.setPen(QColor(70, 70, 80, 200))
        r = self.rect().adjusted(1, 1, -1, -1)
        p.drawRoundedRect(r, self.pill_radius(), self.pill_radius())

    def pill_radius(self) -> float:
        """Formato de pilula da referencia: raio = metade da altura (nunca maior que a metade da largura)."""
        return min(self.height(), self.width()) / 2.0 - 1

    # ------------------------------------------------------------------------------------------------------- mouse
    def _edge_at(self, local_x: int) -> str | None:
        """Borda horizontal sob o mouse; nenhuma se travada ou minimizada."""
        if self.settings.locked or self.settings.minimized:
            return None
        return geo.edge_hit(local_x, self.width())

    def mousePressEvent(self, e) -> None:                                       # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            edge = self._edge_at(int(e.position().x()))
            if edge:                                                             # MC-R19: arrastar a borda muda a largura
                self._resize = (edge, int(e.globalPosition().x()), self.x(), self.width())
                self._drag = None
                return
            self._drag, self._moved = e.globalPosition().toPoint() - self.frameGeometry().topLeft(), False
            self._pinned = self.settings.locked                                  # travada: o clique abre o painel, nunca arrasta

    def mouseDoubleClickEvent(self, e) -> None:                                 # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self._edge_at(int(e.position().x())):
            self.settings.bar_w = 0                                              # duplo clique na borda: volta a seguir o conteudo
            self._resize = None
            self._save_screen_layout()
            self._fit_width()

    def mouseMoveEvent(self, e) -> None:                                        # noqa: N802
        rz = getattr(self, "_resize", None)
        if rz is not None and e.buttons() & Qt.MouseButton.LeftButton:
            edge, gx, left, width = rz
            area = geo.pick_screen(screen_bounds(), self.x(), self.y(), self.width(), self.height())
            nl, nw = geo.resize_horizontal(left, width, edge, int(e.globalPosition().x()) - gx, area, margin=0)
            capw = max(geo.MIN_BAR_W, area.width - SCREEN_MARGIN)
            if nw > capw:                                                        # o teto nao pode mexer na borda oposta
                nl = nl + nw - capw if edge == "left" else nl
                nw = capw
            self.settings.bar_w = nw
            self.move(nl, self.y())
            self._fit_width()
            self._sync_details()
            return
        if not e.buttons():                                                      # cursor de redimensionar so sobre a borda
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._edge_at(int(e.position().x())) else Qt.CursorShape.ArrowCursor)
        if self._drag is not None and not getattr(self, "_pinned", False) and e.buttons() & Qt.MouseButton.LeftButton:
            self._moved = True
            self.move(self._clamped(e.globalPosition().toPoint() - self._drag))
            self._sync_details()

    def leaveEvent(self, e) -> None:                                            # noqa: N802
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:                                     # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            if getattr(self, "_resize", None) is None and self._drag is None:    # soltou um clique que nao comecou aqui (ex.: 2o clique do duplo)
                return
            if getattr(self, "_resize", None) is not None:
                self._resize = None
                self.settings.x, self.settings.y = self.x(), self.y()
                self._save_screen_layout()
                return
            if not self._moved:
                self.toggle_details()
            else:
                self.settings.x, self.settings.y = self.x(), self.y()
                self._adopt_screen_layout()
                self.settings.x, self.settings.y = self.x(), self.y()
                self._save_screen_layout()
            self._drag = None

    # ------------------------------------------------------------------------------------ por monitor (MC-R19)
    def _screen_key(self) -> str | None:
        scr = QGuiApplication.screenAt(self.frameGeometry().center())
        if scr is None:
            return None
        g = scr.geometry()
        return geo.screen_key(scr.name(), g.width(), g.height())

    def _save_screen_layout(self) -> None:
        """Guarda posicao e largura NESTE monitor e salva. Nao mexe em outros monitores."""
        key = self._screen_key()
        if key is not None:
            layouts = dict(self.settings.screen_layouts)
            layouts.pop(key, None)                                               # reinsere no fim: o mais recente nunca e expulso
            layouts[key] = {"x": self.x(), "y": self.y(), "w": self.settings.bar_w}
            self.settings.screen_layouts = dict(list(layouts.items())[-16:])
        cfg.save(self.settings)

    def _adopt_screen_layout(self) -> None:
        """Soltou a barra em outro monitor que ja tem tamanho guardado: adota a largura dele."""
        key = self._screen_key()
        saved = self.settings.screen_layouts.get(key) if key else None
        if saved is not None and saved["w"] != self.settings.bar_w:
            self.settings.bar_w = saved["w"]
            self._fit_width()

    def contextMenuEvent(self, e) -> None:                                      # noqa: N802
        m = QMenu(self)
        m.addAction("Expandir painel" if not self.details.isVisible() else "Fechar painel", self.toggle_details)
        m.addAction("Atualizar agora", self.action_refresh)
        n = QAction("Notificacoes", m, checkable=True, checked=self.settings.notifications)
        n.toggled.connect(self.set_notifications)
        m.addAction(n)
        h = QAction("Avisar quando um PR precisar de mim", m, checkable=True, checked=self.settings.notify_human)
        h.toggled.connect(self.set_notify_human)
        m.addAction(h)
        m.addAction("Minimizar para icone", self.toggle_minimized)
        self._customize_menu(m)
        m.addSeparator()
        m.addAction("Ocultar barra (o Cockpit e a coleta continuam)", lambda: self.core.set_bar_enabled(False))
        m.addAction("Sair do P2S Studio (encerra tudo)", self.close_app)
        m.exec(e.globalPos())

    def _customize_menu(self, m: QMenu) -> None:
        p = self._prefs()
        mode = m.addMenu("Modo")
        for key in lp.MODES:
            a = QAction(lp.MODE_LABEL[key], mode, checkable=True, checked=p.mode == key)
            a.triggered.connect(lambda _=False, k=key: self.set_mode(k))
            mode.addAction(a)
        show = m.addMenu("Mostrar")
        for key in lp.SHOW_KEYS:
            a = QAction(lp.SHOW_LABEL[key], show, checkable=True, checked=p.show[key])
            a.triggered.connect(lambda checked=False, k=key: self.set_show(k, checked))
            show.addAction(a)
        lock = QAction("Travar posição e tamanho", m, checkable=True, checked=p.locked)
        lock.triggered.connect(self.set_locked)
        m.addAction(lock)
        icons = m.addMenu("Tamanho do ícone")
        for px in (0, 16, 22, 28, 36):
            a = QAction("Padrão" if px == 0 else f"{px} px", icons, checkable=True, checked=self.settings.icon_px == px)
            a.triggered.connect(lambda _=False, v=px: self.set_icon_px(v))
            icons.addAction(a)
        op = m.addMenu("Opacidade")
        for v in (1.0, 0.88, 0.7, 0.5):
            a = QAction(f"{round(v * 100)}%", op, checkable=True, checked=abs(self.settings.opacity - v) < 0.01)
            a.triggered.connect(lambda _=False, x=v: self.set_opacity(x))
            op.addAction(a)
        ac = m.addMenu("Recolher o painel sozinho")
        for sec in (0, 30, 60, 300):
            a = QAction("Nunca" if sec == 0 else f"após {sec} s sem uso", ac, checkable=True, checked=p.auto_collapse_s == sec)
            a.triggered.connect(lambda _=False, v=sec: self.set_auto_collapse(v))
            ac.addAction(a)

    # ---------------------------------------------------------------------------------------------------- painel/estado
    def toggle_details(self) -> None:
        if self.details.isVisible():
            self.details.close_panel()
        else:
            self.details.open_panel()

    def close_panel(self) -> None:
        """Fecha SO o painel (acao distinta de `close_app`, que encerra a barra)."""
        self.details.close_panel()

    def _clamped(self, pos: QPoint) -> QPoint:
        area = geo.pick_screen(screen_bounds(), pos.x(), pos.y(), self.width(), self.height())
        x, y = geo.clamp_window(pos.x(), pos.y(), self.width(), self.height(), area, margin=0)
        return QPoint(x, y)

    def _sync_details(self) -> None:
        """Enquanto o usuario nao moveu o painel, ele acompanha a barra; depois disso e independente (so respeita os limites da tela)."""
        if self.details.isVisible() and not self.details.user_moved:
            self.details.place_near_bar()

    def keyPressEvent(self, e) -> None:                                         # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.close_panel()
        else:
            super().keyPressEvent(e)

    def toggle_minimized(self) -> None:
        self.settings.minimized = not self.settings.minimized
        cfg.save(self.settings)
        mini = self.settings.minimized
        self.apply_prefs()
        self._sync_badge()
        if mini:
            self.details.hide()

    def set_runtime_pin(self, st) -> None:
        """So divergencia comprovada vira o aviso vermelho; 'nao deu para saber' fica no log e no tooltip da engrenagem."""
        self.runtime_pin = st
        w = self.details.pin_warning
        w.setText(st.message if st.ok is False else "")
        w.setVisible(st.ok is False)
        self.gear.setToolTip(f"runtime: {st.message}")

    def set_notify_human(self, on: bool) -> None:
        self.settings.notify_human = on
        cfg.save(self.settings)

    def _sync_badge(self) -> None:
        inbox = self.inbox
        if inbox is None or self.settings.minimized:
            self.human_badge.setVisible(False)
            return
        short = "badge" in getattr(self, "_compact", ())                      # monitor estreito: "⚑ 2"; o tooltip guarda o texto inteiro
        if inbox.state != "lido":
            self.human_badge.setText("<span style='color:#8a8f98;font-size:12px'>&#9873; ?" + ("" if short else " para você") + "</span>")
            self.human_badge.setToolTip(f"Precisa de você: indisponível ({inbox.reason})")
            self.human_badge.setVisible(True)
            return
        n = len(inbox.items)
        self.human_badge.setText(f"<b style='color:#ffc233;font-size:12px'>&#9873; {n}" + ("" if short else " para você") + "</b>")
        self.human_badge.setToolTip("\n".join([f"Precisa de você: {n} PR(s)"]
                                              + [f"{i.pr_ref} {i.risk} HEAD {i.head_sha[:7]} · espera há {waited(i.waiting_s)}" for i in inbox.items]))
        self.human_badge.setVisible(n > 0)

    def set_notifications(self, on: bool) -> None:
        self.settings.notifications = on
        cfg.save(self.settings)

    def report(self, r: ctl.Result) -> None:
        self.result.emit(r.ok, r.message)

    # ------------------------------------------------------------------------------------------------ acoes (botoes)
    def action_repo(self) -> None:
        self.report(ctl.open_url(ctl.REPO_URL))

    def action_project(self) -> None:
        self.report(ctl.open_url(ctl.PROJECT_URL))

    def action_copy_diag(self) -> None:
        if not self.snap:
            self.report(ctl.Result(False, "sem coleta ainda: nada para copiar"))
            return
        text = ctl.diagnostic_text(self.snap)
        QApplication.clipboard().setText(text)
        ok = QApplication.clipboard().text() == text                              # prova: le de volta
        self.report(ctl.Result(ok, f"diagnostico copiado ({len(text)} caracteres)" if ok else "falha ao copiar para a area de transferencia"))

    def action_refresh(self) -> None:
        self._refresh_pending = True
        self.worker.refresh(force=True)
        QTimer.singleShot(15000, self._refresh_timeout)

    def _refresh_timeout(self) -> None:
        if self._refresh_pending:
            self._refresh_pending = None
            self.report(ctl.Result(False, "atualizar: sem resposta da coleta em 15 s"))

    def _run_async(self, fn: Callable[[], ctl.Result]) -> None:
        def go() -> None:
            try:
                r = fn()
            except Exception as exc:                                             # noqa: BLE001 — falha vira mensagem, nunca sucesso falso
                r = ctl.Result(False, f"erro inesperado: {type(exc).__name__}: {exc}")
            self.result.emit(r.ok, r.message)
            self.worker.refresh(force=False)
        threading.Thread(target=go, name="agent-bar-control", daemon=True).start()

    def action_approve(self) -> None:
        """S00-14: aprova o HEAD mostrado. Confirmacao aqui (thread da UI); nova leitura do HEAD/CI e o comentario, fora dela."""
        from agent_bar import approvals as ap
        if os.environ.get("AGENT_BAR_OBSERVE_ONLY") == "1":
            self.report(ctl.Result(False, "instância somente leitura: aprovação desativada"))
            return
        row = self.details.operations.selected_approval
        if row is None or not row.can_approve:
            self.report(ctl.Result(False, f"aprovação indisponível: {row.blocked_reason if row else 'nenhum PR aguardando'}"))
            return
        if not self.confirm(ap.confirmation_text(row)):
            self.report(ctl.Result(False, "aprovação cancelada: nada foi postado"))
            return
        self.details.set_status(True, f"conferindo o HEAD de {row.pr_ref} antes de postar...")

        def go() -> ctl.Result:
            ok, msg = ap.approve(col.run_gh, row, confirm=lambda _text: True)      # ja confirmado acima, na thread da UI
            self.worker.refresh(force=True)
            return ctl.Result(ok, msg)
        self._run_async(go)

    def _apply_activity(self, a, now: float | None = None) -> None:
        """Conexao (selo) e atividade (anel + numero) separadas. Leitura velha vira STALE sem nova coleta."""
        acts = getattr(self.snap, "activity", None) or {}
        act = acts.get(a.name) or AgentActivity(Activity.UNKNOWN, lines=["atividade não coletada"])
        act = act.aged(self.wall() if now is None else now, -math.inf if self._stalled else STALE_S)   # parada: toda leitura é velha
        self.icons[a.name].set_state(a.level, act.state)
        t_now = self.wall() if now is None else now
        self._executed[a.name] = ((act.word() or ACT_LABEL[act.state]) + (f" · {act.running} em execução" if act.running else "")
                                  + (f" · última leitura há {ago(t_now - act.at)}" if act.state is Activity.STALE and act.at else ""))
        self.details.roles_card.set_executed(self._executed)                     # medido agora; separado do papel declarado
        if act.state in SPINNING:
            self.run_since.setdefault(a.name, self.wall() if now is None else now)
        else:
            self.run_since.pop(a.name, None)
        self._agent_state[a.name] = act.state
        self.labels[a.name].setText(agent_title(a.name, act))
        self.sublabels[a.name].setText(agent_subline(act))
        tip = agent_tooltip(a, act)
        self.labels[a.name].setToolTip(tip)
        self.icons[a.name].setToolTip(tip)

    def stalled_text(self) -> str:
        """"coleta parada há X" enquanto estiver parada; vazio com a coleta em dia."""
        return f"coleta parada há {ago(self.monotonic() - self._read_at)}" if self._stalled else ""

    def _sync_stale_note(self) -> None:
        self.stale_note.setText("⚠" if "short_note" in getattr(self, "_compact", ()) else self.stalled_text())

    def _show_stalled(self) -> None:
        """A coleta parou: a tela diz isso, em vez de seguir com ponto verde, cronômetro correndo e número velho."""
        self._stalled = True
        text = self.stalled_text()
        self._sync_stale_note()
        self.stale_note.setToolTip(f"{text.capitalize()}. O que está na barra é a última leitura.")
        self.stale_note.setVisible(not self.settings.minimized)
        if self.snap is not None:
            for a in [*self.snap.agents(), *self.snap.local_agents()]:
                self._apply_activity(a)
        for chip in self.engine_chips.values():
            chip.set_stale(True)
            chip.tick(self._read_wall)                                           # o cronômetro para na última leitura
        for chip in self.session_chips.values():
            chip.view = stalled_view(chip.view)
            chip.tick(self._read_wall)
        if self._strip is not None:
            old = expired(self._strip)
            self.resources.set_model(old)
            self.resources.setToolTip(esc(old.tooltip).replace(chr(10), "<br>"))
        self.p2s_chip.setText("Sessões ?")
        self.p2s_chip.setToolTip(f"{text}: sessões e locks não estão sendo lidos")
        if self._featured is not None:
            old = self._featured
            self.workflow.show_model(dataclasses.replace(old, title=f"⚠ {old.title}", step=text, fraction=None,
                                                         tooltip=f"{text.capitalize()}: esta é a última leitura.\n{old.tooltip}"))
        self.details.set_stalled(text)
        self._tick_clocks()                                                      # some o cronômetro de quem não prova que roda
        self._sync_animation()
        self._fit_width()

    def _check_stale(self) -> None:
        if self.monotonic() - self._read_at > max(STALL_MIN_S, STALL_CYCLES * self.settings.local_interval_s):
            self._show_stalled()
        elif self.snap is not None:
            for a in [*self.snap.agents(), *self.snap.local_agents()]:
                self._apply_activity(a)
            self._sync_animation()

    def _apply_engines(self, runs) -> None:
        """Um chip por tipo de execucao viva; some quando o processo acaba. Sem tabela de processos: nada (nunca inventa)."""
        runs = runs or []
        keep = {r.kind for r in runs}
        for kind in list(self.engine_chips):
            if kind not in keep:
                w = self.engine_chips.pop(kind)
                self.engines_box.removeWidget(w)
                w.deleteLater()
        for r in runs:
            chip = self.engine_chips.get(r.kind)
            if chip is None or chip.run.pid != r.pid:
                if chip is not None:
                    self.engines_box.removeWidget(chip)
                    chip.deleteLater()
                chip = EngineChip(r, self)
                self.engine_chips[r.kind] = chip
                self.engines_box.addWidget(chip)
            chip.run = r
        if "vray" in self.engine_chips:
            self.engine_chips["vray"].mode = live_vray_mode(getattr(self.snap, "runs", None), dt.datetime.now(dt.timezone.utc))
        rows, _ = bar_sessions(getattr(self.snap, "p2s", None), heartbeats=getattr(self.snap, "heartbeats", None))
        self._featured = featured_workflow(getattr(self.snap, "runs", None), rows, dt.datetime.now(dt.timezone.utc))
        self.workflow.show_model(self._featured)
        self.workflow.setVisible(bool(self.workflow.text()) and not self.settings.minimized and self._shown()["executors"])
        self._layout_engines()
        self._tick_clocks()

    def _apply_sessions(self, view, heartbeats=None) -> None:
        """Um chip por sessao P2S ativa (checkpoint). Nada de sessao -> nenhum chip. O clique abre o painel."""
        rows, extra = bar_sessions(view, heartbeats=heartbeats)
        if not self._prefs().show["timers"]:
            rows = [dataclasses.replace(r, started=None) for r in rows]          # sem cronometro: nenhum tempo na faixa
        keep = {r.id for r in rows}
        for sid in list(self.session_chips):
            if sid not in keep:
                w = self.session_chips.pop(sid)
                self.sessions_box.removeWidget(w)
                w.deleteLater()
        for r in rows:
            chip = self.session_chips.get(r.id)
            if chip is None:
                chip = SessionChip(r, on_click=lambda _sid: self.details.open_panel() if not self.details.isVisible() else None,
                                   parent=self, on_dark=True)                     # a barra tem fundo escuro fixo
                self.session_chips[r.id] = chip
                self.sessions_box.addWidget(chip)
            chip.view = r
            chip.tick(self.wall())                                               # o chip novo ja nasce com o tempo real
        self._more_sessions = extra
        self._layout_sessions()

    def _apply_resources(self, s) -> None:
        p2s = getattr(s, "p2s", None)
        read = p2s is not None and not getattr(p2s, "error", None)
        nlocks = len(p2s.locks) if read else None
        total = len({name for name, _ in LOCK_ROWS} | {lk.name for lk in p2s.locks}) if read else None
        engines = getattr(s, "engines", None)
        conflicts = ([undeclared_lock(p2s, engines, name) for name, _ in LOCK_ROWS]    # os mesmos locks do card do painel
                     if read and engines is not None else [])
        warning = "; ".join(dict.fromkeys(c for c in conflicts if c))
        unread = read and engines is None and nlocks < total                    # sem processos: "sem lock" não é "livre"
        m = strip_model(getattr(s, "host", None), getattr(s, "gpu", None), time.monotonic(), nlocks, getattr(s, "queues", None),
                        total, warning, unread)
        self._strip = m
        self.resources.set_model(m)
        self.resources.setToolTip(esc(m.tooltip).replace(chr(10), "<br>"))
        self._resources_visible = m.visible
        self.resources.setVisible(m.visible and not self.settings.minimized and self._shown()["resources"])

    def _layout_sessions(self) -> None:
        mini = self.settings.minimized
        self.resources.setVisible(getattr(self, "_resources_visible", False) and not mini and self._shown()["resources"])
        show = self._shown()["sessions"]
        for c in self.session_chips.values():
            c.setVisible(not mini and show)
        extra = getattr(self, "_more_sessions", 0)
        self.sessions_more.setText(f"+{extra}" if extra else "")
        self.sessions_more.setVisible(bool(extra) and not mini and show)
        self._fit_width()

    def _fit_width(self) -> None:
        """Largura segue o conteudo (nada cortado, sem vazio), entre BAR_W e a largura do monitor. Minimizada: icone."""
        if self.settings.minimized:
            self.setMinimumSize(0, 0)                                            # o minimo imposto pela largura normal nao segura o icone
            self.sep_agents.setVisible(False)                                    # icone so: sem regua de grupo (senao 54 px)
            self.stale_note.setVisible(False)
            self.sep_res.setVisible(False)
            self.resize(44, 44)
            return
        if getattr(self, "_fitting", False):
            return
        self._fitting = True
        try:
            self._fit_width_inner()
        finally:
            self._fitting = False

    def _fit_width_inner(self) -> None:
        area = geo.pick_screen(screen_bounds(), self.x(), self.y(), self.width(), self.height())
        manual = self.settings.bar_w
        cap = max(geo.MIN_BAR_W, area.width - SCREEN_MARGIN)
        limit = min(max(geo.MIN_BAR_W, manual), cap) if manual else cap
        self._shed = set()
        self._shed_agents = set()
        self._compact = set()
        self._apply_compact()                                                    # antes: o "+N" lê as linhas já de volta
        self._apply_group_visibility()
        key = self._fit_key(limit, cap)
        cached = getattr(self, "_fit_cache", None)
        if cached is not None and cached[0] == key:                              # mesma largura e conteúdo: mesmo corte
            self._shed, self._shed_agents, self._compact = (set(x) for x in cached[1:])
            self._apply_compact()
            self._apply_group_visibility()
            self._needed_width()
        else:
            self.layout().invalidate()                                           # conteudo mudou (texto/chips): recalcula
            self._shed_to(limit)                                                 # falta largura: omite o de menor prioridade
            self._fit_cache = (key, frozenset(self._shed), frozenset(self._shed_agents), frozenset(self._compact))
        hint = self.layout().sizeHint().width()
        if manual:
            w = min(max(limit, hint), max(limit, cap))                           # esgotou o que da pra omitir: cresce em vez de cortar
        else:
            w = min(max(BAR_W, hint), cap)                                       # o piso de BAR_W nunca passa do monitor
        h = max(BAR_H, self.layout().minimumSize().height())                     # fonte ou escala maiores: a barra cresce
        if (w, h) != (self.width(), self.height()):
            self.layout().activate()                                             # minimo velho (grupos recem-omitidos) seguraria a janela larga demais
            self.resize(w, h)
            self.move(self._clamped(self.pos()))
            self._sync_details()

    def _fit_key(self, limit: int, cap: int) -> tuple:
        """Tudo o que muda o corte, lido com nada cortado. Do texto conta a largura que ele pede: um relógio que anda
        sem mudar de largura não refaz o corte."""
        widgets = tuple((w.isHidden(), w.minimumWidth(), w.sizeHint().width() if isinstance(w, QLabel) else -1)
                        for w in self.findChildren(QWidget) if w.window() == self)    # o painel é outra janela
        chips = tuple((sid, state_rank(c.view)) for sid, c in self.session_chips.items())
        agents = tuple((n, self._is_idle(n), self._local_live.get(n, False)) for n in self.labels)    # todos, não só os locais
        return (limit, cap, self.logicalDpiX(), widgets, chips, tuple(self.engine_chips), agents)

    def _apply_compact(self) -> None:
        self.brand.set_compact("brand" in self._compact)
        self.resources.set_short("extra" in self._compact)
        tight = "spacing" in self._compact
        self.layout().setSpacing(8 if tight else 14)
        self.layout().setContentsMargins(12 if tight else 20, BAR_PAD_V, 12 if tight else 18, BAR_PAD_V)
        self.workflow.set_short("short_flow" in self._compact)
        if getattr(self, "_stalled", False):
            self._sync_stale_note()
        self._sync_badge()

    def _is_idle(self, name: str) -> bool:
        return self._agent_state.get(name, Activity.UNKNOWN) not in (*SPINNING, *WAITING, Activity.FAILED)

    def _set_step(self, step: str, on: bool) -> None:
        """Liga ou desfaz um passo de economia de largura."""
        if step in self.SHED_ORDER:
            (self._shed.add if on else self._shed.discard)(step)
        elif step == "idle_agents":
            quiet = {n for n in self.agent_boxes if self._local_live.get(n, False) and self._is_idle(n)}
            self._shed_agents = self._shed_agents | quiet if on else self._shed_agents - quiet
        else:
            (self._compact.add if on else self._compact.discard)(step)
        self._apply_compact()
        self._apply_group_visibility()

    def _needed_width(self) -> int:
        for inner in self.findChildren(QLayout):                                 # layout aninhado guarda o tamanho antigo
            inner.invalidate()
        for box in (*self.agent_boxes.values(), self.brand, self.resources, self.workflow):
            box.layout().activate()                                              # senao a caixa mantem a largura de antes
            box.updateGeometry()
        self.layout().invalidate()
        self.layout().activate()
        return self.layout().sizeHint().width()

    def _shed_to(self, limit: int) -> None:
        """Ate caber em `limit`. Uma regra so: corta na ordem de WIDTH_STEPS, e o que e parado ou medida da maquina nao
        volta, mesmo que sobre espaco; por isso estreitar nunca faz nada disso reaparecer. So o vivo aproveita a sobra,
        tentando nesta ordem: executor, sessao, progresso (que so volta com as duas pilulas), "+N" e etapa. As duas
        pilulas dividem uma coluna, da largura da mais larga: quem sai primeiro e a pilula mais larga, seja qual for.
        Claude e GitHub (o icone), o botao Cockpit e a engrenagem nunca saem (o minimo irredutivel cabe em MIN_BAR_W)."""
        applied = []
        for step in self.WIDTH_STEPS:
            if self._needed_width() <= limit:
                break
            if step in self.SHED_ORDER and not self._hides(step):
                continue
            self._set_step(step, True)
            applied.append(step)
        self._shed_agent_boxes(limit)
        for step in reversed(applied):
            if step not in self.LIVE_STEPS or (step == "progress" and self._shed & {"sessions", "executors"}):
                continue
            self._try_restore(step, limit)

    def _hides(self, group: str) -> bool:
        """O grupo tem algo à vista para esconder? Sem isso o corte não o aplica nem o conta no "+N". Medir a largura
        antes e depois não serve: as duas pilulas dividem uma coluna, e tirar uma só pode não liberar nada."""
        show = self._prefs().show
        if group == "strip":
            return show["sessions"]
        if group == "resources":
            return show["resources"] and getattr(self, "_resources_visible", False)
        if group == "progress":
            return show["executors"] and bool(self.workflow.text())
        if group == "sessions":
            return show["sessions"] and bool(self.session_chips)
        if group == "executors":
            return show["executors"] and bool(self.engine_chips)
        return show[group]

    def _try_restore(self, step: str, limit: int) -> None:
        self._set_step(step, False)
        if self._needed_width() > limit:
            self._set_step(step, True)

    def _shed_agent_boxes(self, limit: int) -> None:
        """Tudo ja foi encurtado e ainda nao cabe (monitor muito estreito): omite os agentes locais, do ultimo para o primeiro,
        ate caber (Claude e GitHub ficam sempre); o que sumiu vira "+N" com a lista no tooltip."""
        live = [n for n in self.agent_boxes if self._local_live.get(n, False)]
        for name in sorted(reversed(live), key=lambda n: not self._is_idle(n)):      # o parado sai primeiro
            if self._needed_width() <= limit:
                break
            self._shed_agents.add(name)
            self._apply_group_visibility()

    def _apply_group_visibility(self) -> None:
        mini, shown = self.settings.minimized, self._shown()
        self.pr.setVisible(not mini and shown["prs"])
        self.stale_note.setVisible(getattr(self, "_stalled", False) and not mini)
        self.brand.setVisible(not mini and "logo" not in getattr(self, "_compact", ()))
        for name, box in self.agent_boxes.items():                               # segue minimizar e a preferencia "agentes"
            box.setVisible(self._local_live.get(name, False) and not mini and shown["agents"]
                           and name not in getattr(self, "_shed_agents", ()))
        compact, shed = getattr(self, "_compact", set()), getattr(self, "_shed", set())
        show_agents = not mini and self._prefs().show["agents"]
        for name, label in self.labels.items():                                   # agente parado: so o icone
            quiet = "idle" in compact and self._is_idle(name)
            label.setVisible(show_agents and not quiet)
            self.sublabels[name].setVisible(show_agents and not quiet)
        self.resources.setVisible(getattr(self, "_resources_visible", False) and not mini and shown["resources"])
        self.p2s_chip.setVisible(not mini and shown["sessions"] and "strip" not in shed)
        one = "one_chip" in compact
        for i, c in enumerate(sorted(self.session_chips.values(), key=lambda c: state_rank(c.view))):   # o que executa fica
            c.setVisible(not mini and shown["sessions"] and (i == 0 or not one))
        more = getattr(self, "_more_sessions", 0) + (max(0, len(self.session_chips) - 1) if one else 0)
        self.sessions_more.setText(f"+{more}" if more else "")
        self.sessions_more.setVisible(bool(more) and not mini and shown["sessions"])
        self.sep_agents.setVisible(not mini and (shown["agents"] or shown["prs"]) and (shown["sessions"] or shown["executors"]))
        self.sep_res.setVisible(not mini and (shown["sessions"] or shown["executors"])
                                and (shown["resources"] and getattr(self, "_resources_visible", False)))
        chips = sorted(self.engine_chips.values(), key=lambda c: c.run.kind != "vray")   # estreito: o render fica
        limit = 1 if one else ENGINE_MAX
        for i, c in enumerate(chips):
            c.setVisible(not mini and shown["executors"] and i < limit)
        extra = chips[limit:]
        self.engines_more.setText(f"+{len(extra)}" if extra else "")
        self.engines_more.setToolTip("\n".join(c.run.label for c in extra))
        self.engines_more.setVisible(bool(extra) and not mini and shown["executors"])
        self.workflow.setVisible(bool(self.workflow.text()) and not mini and shown["executors"] and "progress" not in shed)
        hidden = [k for k in self.SHED_ORDER if k in shed and self._hides(k)]
        hidden += [n for n in self.agent_boxes if n in getattr(self, "_shed_agents", ()) and self._prefs().show["agents"]]
        names = [self.SHED_NAMES.get(k, k) for k in hidden]
        rows = self.resources.hidden_names() if getattr(self, "_resources_visible", False) and shown["resources"] else []
        if rows:                                                                  # a 2a coluna saiu: a barra avisa
            names.append(f"parte dos recursos ({', '.join(rows)})")
        self.shed_more.setText(f"+{len(names)}" if names else "")
        self.shed_more.setToolTip("Fora da barra nesta largura: " + ", ".join(names) if names else "")
        self.shed_more.setVisible(bool(names) and not mini)

    def _layout_engines(self) -> None:
        """No maximo ENGINE_MAX chips na faixa (o resto vira "+N" com a lista no tooltip); minimizado, nenhum."""
        self._apply_group_visibility()

    def _tick_clocks(self, now: float | None = None) -> None:
        t = self.wall() if now is None else now
        show = self._prefs().show
        for name, clock in self.clocks.items():
            since = self.run_since.get(name)
            clock.setVisible(since is not None and not self.settings.minimized and show["timers"] and show["agents"])
            if since is not None:
                clock.setText(elapsed_text(t - since))
        for chip in self.engine_chips.values():
            chip.show_timer = show["timers"]
            chip.tick(self._read_wall if self._stalled else t)
        active = bool(self.run_since or self.engine_chips)
        if active and not self.clock_timer.isActive():
            self.clock_timer.start()
        elif not active and self.clock_timer.isActive():
            self.clock_timer.stop()

    def _sync_animation(self) -> None:
        working = any(i.working for i in self.icons.values())
        if working and not self.anim_timer.isActive():
            self.anim_timer.start()
        elif not working and self.anim_timer.isActive():
            self.anim_timer.stop()

    def _tick_animation(self) -> None:
        for icon in self.icons.values():
            if icon.working:
                icon.phase += 1
                icon.update()

    def confirm(self, text: str) -> bool:
        return QMessageBox.question(self, "Confirmar", text) == QMessageBox.StandardButton.Yes

    @property
    def cockpit(self):
        return self.core.cockpit

    def action_cockpit(self) -> None:
        """Abre (ou traz para a frente) o cockpit ACP: janela propria, mesmo processo (SPEC AGENT-BAR-COCKPIT-ACP, D2)."""
        self.core.open_cockpit()

    def close_app(self) -> None:
        """Encerra o app inteiro pelo núcleo: agentes do Cockpit, coleta, bandeja e processo."""
        self.details.close()
        self.core.shutdown()

    # ------------------------------------------------------------------------------------------------------ snapshot
    def on_snapshot(self, s: Snapshot) -> None:
        if s is not self.snap:                                                    # reaplicar a mesma leitura não a rejuvenesce
            self._read_at, self._read_wall = self.monotonic(), self.wall()
            self._stalled = False
            self.stale_note.setVisible(False)
        self.snap = s
        self.gear.setText("DEMO" if s.observation.source == "demonstração" else "&#9881;")
        for a in s.local_agents():
            live = a.level is not Level.GRAY                                     # conectado/atencao; desligado ou ausente nao ocupa a barra
            self._local_live[a.name] = live
            self._apply_group_visibility()
            self._apply_activity(a)
        for a in s.agents():
            self._apply_activity(a)
            if self.settings.notifications and self.tray and a.level is Level.RED and self._levels.get(a.name) not in (None, Level.RED):
                self.tray.showMessage("P2S Studio", a.line(), QSystemTrayIcon.MessageIcon.Warning)
            if a.label != "Coletando":                                            # marcador de espera não é um estado anterior
                self._levels[a.name] = a.level
        self._apply_engines(getattr(s, "engines", None))
        for chip in self.engine_chips.values():
            chip.set_stale(self._stalled)
        self._sync_animation()
        self.inbox = self.core.inbox if self.core.snap is s else human_inbox(s.approvals)   # o aviso é do núcleo
        self._sync_badge()
        q = s.pr_queue
        self.pr.setText(f"PRs {len(q.rows)}" if not (q.error and not q.rows) else "PRs ?")
        self.pr.setToolTip("fila de PRs da org: " + (", ".join(f"{k} {v}" for k, v in q.counts().items()) or "nenhum aberto")
                           + (f" (erro: {q.error})" if q.error else ""))
        self._apply_sessions(s.p2s, getattr(s, "heartbeats", None))
        self._apply_resources(s)
        chip, tip = p2s_strip_text(s.p2s, self._prefs().show["locks"], s.engines)
        self.p2s_chip.setText(chip)
        self.p2s_chip.setToolTip(tip)
        self._fit_width()                                                          # texto novo dos rotulos muda a largura
        self.gear.setToolTip(f"runtime: {self.runtime_pin.message}" if getattr(self, "runtime_pin", None) else "P2S Studio")
        self.details.update_snapshot(s)
        if self._stalled:
            self._show_stalled()
        if self._refresh_pending:
            self._refresh_pending = None
            later = " · GitHub ainda sendo lido" if self.worker.github_pending() else ""
            self.report(ctl.Result(True, f"atualizado (coleta {hhmm(s.at)}){later}"))
