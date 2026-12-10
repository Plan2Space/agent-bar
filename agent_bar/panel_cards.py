"""panel_cards.py — cards de sessão agrupados por estado e medidores de recursos do painel (MISSION-CONTROL-002 MC-R07/R08/R16).

Só apresentação: os dados vêm de `session_views`/`Snapshot`. O grupo diz o que cada sessão PRECISA do Felipe ou do
sistema; "em curso" declarado sem heartbeat cai em "Sem confirmação" (nunca em "Em andamento"), por honestidade (OBS-R2).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import os
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from agent_bar.activity import Activity
from agent_bar.cockpit.ui.mission import (
    ResourceMeter,
    SessionCard,
    SessionView,
    TitleIcon,
    effective_state,
)
from agent_bar.gpu_telemetry import STALE_S, GpuView
from agent_bar.host_telemetry import HostSample
from agent_bar.p2s_sessions import P2SView, undeclared_lock
from agent_bar.session_heartbeats import merge_views
from agent_bar.session_views import to_view

GROUPS: tuple[tuple[str, str], ...] = (
    ("need", "Precisa de atenção"), ("run", "Em andamento"), ("unk", "Sem confirmação"), ("idle", "Concluídas"))
_NEED = {Activity.WAITING_RESOURCE, Activity.WAITING_DEPENDENCY, Activity.RATE_LIMITED, Activity.FAILED, Activity.STALE}
_RUN = {Activity.RUNNING, Activity.BACKGROUND_RUNNING}


HISTORY_AFTER_S = 24 * 3600.0


def is_history(v: SessionView) -> bool:
    """Checkpoint velho (>24 h) sem nenhum heartbeat: não é "sem confirmação" corrente, é histórico."""
    return v.source == "checkpoint" and v.heartbeat_age_s is None and (v.updated_age_s or 0.0) > HISTORY_AFTER_S


def group_of(state: Activity) -> str:
    return "need" if state in _NEED else "run" if state in _RUN else "idle" if state is Activity.IDLE else "unk"


def group_sessions(views: list[SessionView]) -> dict[str, list[SessionView]]:
    out: dict[str, list[SessionView]] = {k: [] for k, _ in GROUPS}
    for v in views:
        out[group_of(effective_state(v))].append(v)
    return out


def views_from_p2s(view: P2SView | None, now: dt.datetime | None = None, heartbeats: dict | None = None) -> list[SessionView]:
    t = now or dt.datetime.now(dt.timezone.utc)
    rows = [] if view is None or view.error else [to_view(r, t) for r in view.sessions]
    return merge_views(rows, heartbeats, t)


class SessionsPanel(QWidget):
    """Cabeçalho por grupo + um SessionCard por sessão (reaproveitado por id). Grupo vazio não aparece."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.cards: dict[str, SessionCard] = {}
        self.show_timers = True                                                # MC-R20: cronometros ocultos tiram o tempo dos cards
        self.show_done = False                                                 # MC-R20: "Concluídas" começam ocultas
        self.headers: dict[str, QLabel] = {}
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(4)
        self.empty = QLabel("Nenhuma sessão P2S declarada")
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self._lay.addWidget(self.empty)
        self.history_open = False                                              # histórico recolhido por padrão; o clique expande
        self.history = ToggleLabel(self, self._toggle_history)                 # com pai: sem pai o Qt o trata como janela e a ponte do tema repinta a cor
        self.history.setTextFormat(Qt.TextFormat.PlainText)
        self.history.setStyleSheet("font-size:11px;padding-top:6px;color:rgb(154,154,162)")
        self.history.setVisible(False)
        self._lay.addWidget(self.history)
        self._last: tuple[list[SessionView], float | None] = ([], None)

    def _toggle_history(self) -> None:
        self.history_open = not self.history_open
        self.set_views(*self._last)

    error = ""                                                                    # por que as sessões não foram lidas

    def set_views(self, views: list[SessionView], now: float | None = None) -> None:
        self._last = (views, now)
        t = time.time() if now is None else now
        everything = list(views)                                               # a idade da ultima atividade olha TODAS, nao so as exibidas
        views = [v for v in views if self.show_done or group_of(effective_state(v)) != "idle"]
        old = [v for v in views if is_history(v)]
        views = [v for v in views if not is_history(v)]
        self.history.setText(f"{'▾' if self.history_open else '▸'} Histórico ({len(old)})")
        self.history.setToolTip("Sessões só com checkpoint de mais de 24 h e sem heartbeat: " + ", ".join(v.name for v in old))
        self.history.setVisible(bool(old))
        if not self.show_timers:
            views = [dataclasses.replace(v, started=None) for v in views]
        groups = group_sessions(views)
        shown_old = old if self.history_open else []
        keep = {v.id for v in views} | {v.id for v in shown_old}
        for sid in [i for i in self.cards if i not in keep]:
            w = self.cards.pop(sid)
            self._lay.removeWidget(w)
            w.deleteLater()
        ages = [a for v in everything for a in (v.heartbeat_age_s, v.updated_age_s) if a is not None]
        if not views and self.error:
            self.empty.setText(f"Sessões sem leitura: {self.error}")
        elif not views:                                                        # coluna vazia: so fatos medidos, nada ficticio
            self.empty.setText("Nenhuma sessão ativa agora" + (f" · última atividade registrada há {ago(min(ages))}" if ages else "")
                               + (f" · {len(old)} no histórico" if old else ""))
        self.empty.setVisible(not views)
        idx = 1
        for key, title in GROUPS:
            items = groups[key]
            head = self.headers.get(key)
            if head is None:
                head = QLabel(self)
                head.setTextFormat(Qt.TextFormat.PlainText)
                tone = "rgb(255,194,51)" if key == "need" else "rgb(230,230,230)"      # painel sempre escuro: cor explicita, nunca a paleta
                head.setStyleSheet(f"font-weight:bold;font-size:11px;padding-top:4px;color:{tone}")
                self.headers[key] = head
                self._lay.insertWidget(idx, head)
            head.setText(f"{title} ({len(items)})")
            head.setVisible(bool(items))
            self._lay.removeWidget(head)
            self._lay.insertWidget(idx, head)
            idx += 1
            for v in items:
                card = self.cards.get(v.id)
                if card is None:
                    card = SessionCard(v, self)
                    self.cards[v.id] = card
                    card.update_view(v, t)
                else:
                    card.update_view(v, t)
                self._lay.removeWidget(card)
                self._lay.insertWidget(idx, card)
                idx += 1
        self._lay.removeWidget(self.history)
        self._lay.insertWidget(idx, self.history)
        idx += 1
        if not self.show_timers:
            shown_old = [dataclasses.replace(v, started=None) for v in shown_old]
        for v in shown_old:                                                    # histórico expandido: cards abaixo do cabeçalho
            card = self.cards.get(v.id)
            if card is None:
                card = SessionCard(v, self)
                self.cards[v.id] = card
            card.update_view(v, t)
            self._lay.removeWidget(card)
            self._lay.insertWidget(idx, card)
            card.setVisible(True)
            idx += 1


class ToggleLabel(QLabel):
    """Rótulo clicável (cabeçalho recolhível)."""

    def __init__(self, parent: QWidget, on_click) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt)
        if e.button() == Qt.MouseButton.LeftButton:
            self._on_click()
        super().mouseReleaseEvent(e)


PRIMARY_DISKS = tuple(x.strip().upper().rstrip("\\") for x in os.environ.get("AGENT_BAR_PRIMARY_DISKS", "C:;E:").split(";") if x.strip())


class ResourcesPanel(QWidget):
    """Medidores reais (MC-R16): CPU, RAM, cada disco, GPU (temperatura, VRAM). Sem leitura = 'desconhecido'."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(2)
        self.meters: dict[str, ResourceMeter] = {}
        self._order = ("cpu", "ram")                                          # fixos; discos vêm depois; GPU por último
        self.more_open = False                                                 # unidades além de C: e E: ficam recolhidas
        self.more = ToggleLabel(self, self._toggle_more)
        self.more.setTextFormat(Qt.TextFormat.PlainText)
        self.more.setStyleSheet("font-size:11px;color:rgb(154,154,162)")
        self.more.setVisible(False)
        self._lay.addWidget(self.more)
        self.source = QLabel()
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setWordWrap(True)
        self.source.setStyleSheet("font-size:10px")
        self._lay.addWidget(self.source)
        self._last_args: tuple | None = None

    def _toggle_more(self) -> None:
        self.more_open = not self.more_open
        if self._last_args is not None:
            self.set_resources(*self._last_args)

    def _meter(self, key: str, label: str) -> ResourceMeter:
        m = self.meters.get(key)
        if m is None:
            m = ResourceMeter(label, self, icon=key.split(":")[0].replace("gpu_temp", "gpu").replace("gpu_vram", "vram"))
            self.meters[key] = m
            self._lay.addWidget(m)
        return m

    def _reorder(self, keys: list[str]) -> None:
        for i, k in enumerate(keys):
            self._lay.removeWidget(self.meters[k])
            self._lay.insertWidget(i, self.meters[k])

    def set_resources(self, host: HostSample | None, gpu: GpuView | None, now_s: float) -> None:
        self._last_args = (host, gpu, now_s)
        self._meter("cpu", "CPU").set_value(None if host is None else host.cpu_pct)
        ram = self._meter("ram", "RAM")
        if host is None or host.ram_used_mib is None or not host.ram_total_mib:
            ram.set_value(None)
        else:
            ram.set_value(host.ram_used_mib / 1024, host.ram_total_mib / 1024, "GB")
        disks = list(host.disks if host else ())
        for d in disks:
            self._meter(f"disk:{d.name}", d.name.rstrip("\\")).set_value(
                d.used_mib / 1024 if d.total_mib else None, d.total_mib / 1024 if d.total_mib else None, "GB")
        live = {f"disk:{d.name}" for d in disks}
        for k in [k for k in self.meters if k.startswith("disk:") and k not in live]:   # disco que sumiu: não mantém valor velho
            w = self.meters.pop(k)
            self._lay.removeWidget(w)
            w.deleteLater()
        age = None if gpu is None else gpu.age_s(now_s)
        g_temp, g_vram = self._meter("gpu_temp", "GPU °C"), self._meter("gpu_vram", "VRAM")
        g_temp.set_value(None if gpu is None else gpu.temp_c, 100.0, "°C", age)
        if gpu is None or gpu.vram_used_mib is None or not gpu.vram_total_mib:
            g_vram.set_value(None)
        else:
            g_vram.set_value(gpu.vram_used_mib / 1024, gpu.vram_total_mib / 1024, "GB", age)
        need = max(m.value_need() for m in self.meters.values())             # uma coluna de valor para o card: o valor mais
        for m in self.meters.values():                                       # largo cabe inteiro e as barras ficam alinhadas
            m.value_w = need
        primary = sorted(k for k in self.meters if k.startswith("disk:") and k[5:].rstrip("\\").upper() in PRIMARY_DISKS)
        others = sorted(k for k in self.meters if k.startswith("disk:") and k not in primary)
        for k in others:
            self.meters[k].setVisible(self.more_open)
        self.more.setText(f"{'▾' if self.more_open else '▸'} Outras unidades ({len(others)})")
        self.more.setVisible(bool(others))
        self._reorder(["cpu", "gpu_temp", "gpu_vram", "ram", *primary, *others])           # prioridade: CPU, GPU, VRAM, RAM, C:, E:
        self._lay.removeWidget(self.more)
        self._lay.insertWidget(4 + len(primary), self.more)
        self.source.setText("GPU: sem leitura" if gpu is None else f"GPU via {gpu.source}"
                            + (f" (vencida há {age:.0f} s)" if age is not None and age > STALE_S else ""))


CARD_CSS = ("QFrame#card{background:rgb(26,28,34);border:1px solid rgb(52,56,66);border-radius:10px}"
            "QLabel{background:transparent}")
BADGE_FREE = "color:rgb(61,220,132);background:rgb(22,48,34);border:1px solid rgb(61,160,100);border-radius:9px;padding:1px 8px;font-size:11px"
BADGE_BUSY = "color:rgb(255,194,51);background:rgb(48,40,18);border:1px solid rgb(120,96,30);border-radius:9px;padding:1px 8px;font-size:11px"
BADGE_UNKNOWN = "color:rgb(154,165,181);background:rgb(34,36,42);border:1px solid rgb(70,74,84);border-radius:9px;padding:1px 8px;font-size:11px"
LOCK_ROWS: tuple[tuple[str, str], ...] = (("sketchup.lock", "SketchUp lock"), ("gpu.lock", "gpu.lock (V-Ray GPU)"))
LOCK_ROW_GAP = 6                       # espaço entre o rótulo e o selo (o mesmo de quando a linha era um layout só)
WRAP_CHUNK = 24                        # maior trecho sem ponto de quebra num detalhe com quebra de linha
WRAP_SEPARATORS = "-_./\\:"            # depois de um destes a linha quebra sem partir um número nem uma palavra
_ZWSP = "\u200b"


def soft_breaks(text: str, chunk: int = WRAP_CHUNK) -> str:
    """Pontos de quebra invisíveis (U+200B) nas palavras maiores que `chunk`: depois de cada separador
    (`WRAP_SEPARATORS`) e, num trecho sem separador, a cada `chunk` caracteres. Sem eles o Qt só quebra a linha onde a
    regra de texto dele permite (num sublinhado, não), e um nome longo alargava o card além do painel em vez de quebrar.
    O texto visível não muda."""
    def word(w: str) -> str:
        if len(w) <= chunk:
            return w
        pieces, start = [], 0
        for i, ch in enumerate(w):
            if ch in WRAP_SEPARATORS:
                pieces.append(w[start:i + 1])
                start = i + 1
        pieces.append(w[start:])
        return _ZWSP.join(p[i:i + chunk] for p in pieces for i in range(0, len(p), chunk))
    return " ".join(word(w) for w in text.split(" "))


def detail_label(text: str, parent: QWidget) -> QLabel:
    """Detalhe cinza embaixo de uma linha de card (locks, filas): quebra de linha, pontos de quebra nos trechos longos e
    dica com o texto inteiro. Um dono, carga ou motivo longo sem espaço quebra em vez de alargar o card."""
    d = QLabel(soft_breaks(text), parent)
    d.setTextFormat(Qt.TextFormat.PlainText)
    d.setWordWrap(True)
    d.setToolTip(text)
    d.setStyleSheet("color:rgb(154,165,181);font-size:11px")
    return d


def card_title(text: str, parent: QWidget | None = None, icon: str | None = None) -> QLabel:
    t = QLabel(text, parent)
    t.setTextFormat(Qt.TextFormat.PlainText)
    t.setStyleSheet("font-weight:bold;font-size:13px;color:rgb(230,230,230)" + (";padding-left:22px" if icon else ""))
    t.setMinimumHeight(20)
    if icon:
        t.icon = TitleIcon(icon, t)                                            # glifo vetorial, filho do titulo (a API do QLabel nao muda)
    return t


def lock_states(view: P2SView | None, now: dt.datetime | None = None, engines=None) -> list[tuple[str, str, str, str]]:
    """(rótulo, estado, detalhe, estilo). Sem leitura do P2S = 'sem leitura' (nunca 'livre' por omissão).
    SketchUp/V-Ray vivo sem lock = 'sem lock' em atenção; `engines=None` (processos não lidos) também não é 'livre'."""
    t = now or dt.datetime.now(dt.timezone.utc)
    held = {} if view is None or view.error else {lk.name: lk for lk in view.locks}
    out = []
    for fname, label in LOCK_ROWS:
        if view is None or view.error:
            out.append((label, "sem leitura", "pasta de locks P2S não lida", BADGE_UNKNOWN))
        elif fname in held:
            lk = held[fname]
            mins = max(0, int((t - lk.since).total_seconds() // 60))
            out.append((label, "ocupado", f"{lk.holder} · há {mins} min", BADGE_BUSY))
        elif conflict := undeclared_lock(view, engines, fname):
            unread = engines is None
            out.append((label, "sem leitura" if unread else "sem lock", conflict, BADGE_UNKNOWN if unread else BADGE_BUSY))
        else:
            out.append((label, "livre", "", BADGE_FREE))
    for fname, lk in ({} if view is None or view.error else {lk.name: lk for lk in view.locks}).items():
        if fname not in dict(LOCK_ROWS):
            mins = max(0, int((t - lk.since).total_seconds() // 60))
            out.append((fname, "ocupado", f"{lk.holder} · há {mins} min", BADGE_BUSY))
    return out


class LocksCard(QWidget):
    """Card "Recursos e locks": uma linha por lock com selo livre/ocupado/sem leitura (só leitura do P2S). O detalhe
    (dono e tempo) fica na linha de baixo, com quebra de linha, como no card "Filas"."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._frame = QFrame(self)
        self._frame.setObjectName("card")
        self._frame.setStyleSheet(CARD_CSS)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._frame)
        self._lay = QVBoxLayout(self._frame)
        self._lay.setContentsMargins(12, 10, 12, 10)
        self._lay.setSpacing(6)
        self._lay.addWidget(card_title("Recursos e locks", self, "cpu"))
        self._rows: list[QWidget] = []

    def set_locks(self, view: P2SView | None, now: dt.datetime | None = None, engines=None) -> None:
        for w in self._rows:
            self._lay.removeWidget(w)
            w.deleteLater()
        self._rows = []
        for label, state, detail, style in lock_states(view, now, engines):
            row = QWidget(self)                                              # rótulo + selo; o detalhe vai na linha de baixo,
            v = QVBoxLayout(row)                                             # com quebra: na mesma linha ele alargava a coluna
            v.setContentsMargins(0, 0, 0, 0)                                 # além do painel e a borda cortava o texto
            v.setSpacing(1)
            top = QHBoxLayout()
            top.setSpacing(LOCK_ROW_GAP)                                     # sem isto herdaria o 1 px do layout de fora
            name = QLabel(f"{label}:", row)
            name.setTextFormat(Qt.TextFormat.PlainText)
            badge = QLabel(state, row)
            badge.setStyleSheet(style)
            badge.setTextFormat(Qt.TextFormat.PlainText)
            top.addWidget(name)
            top.addWidget(badge)
            top.addStretch()
            v.addLayout(top)
            if detail:
                v.addWidget(detail_label(detail, row))
            self._lay.addWidget(row)
            self._rows.append(row)


def queue_badge(state: str) -> str:
    """Selo do card Filas: livre/0 = verde; ocupado/espera = amarelo; sem leitura/indisponível/não configurado = cinza.
    "vencida" (lease que passou do prazo) fica amarelo: foi lida e não é GPU livre."""
    if state in ("livre", "0 pendente(s)"):
        return BADGE_FREE
    if state in ("sem leitura", "indisponível", "não configurado"):
        return BADGE_UNKNOWN
    return BADGE_BUSY


class QueuesCard(QWidget):
    """Card "Filas" (MC-R38): EventStore (pendentes, em execução, DLQ, outbox) e árbitro de GPU (dono, espera, OOM).
    Só leitura: nada aqui admite, libera ou reordena trabalho."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._frame = QFrame(self)
        self._frame.setObjectName("card")
        self._frame.setStyleSheet(CARD_CSS)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._frame)
        self._lay = QVBoxLayout(self._frame)
        self._lay.setContentsMargins(12, 10, 12, 10)
        self._lay.setSpacing(6)
        self._lay.addWidget(card_title("Filas", self, "cpu"))
        self._rows: list[QWidget] = []

    def set_queues(self, view) -> None:
        from agent_bar.queues import panel_rows
        for w in self._rows:
            self._lay.removeWidget(w)
            w.deleteLater()
        self._rows = []
        for label, state, detail in panel_rows(view):
            row = QWidget(self)                                              # rótulo + selo; o detalhe vai na linha de baixo
            v = QVBoxLayout(row)                                             # (card estreito: na mesma linha ele sobrepunha)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(1)
            top = QHBoxLayout()
            name = QLabel(f"{label}:", row)
            name.setTextFormat(Qt.TextFormat.PlainText)
            badge = QLabel(state, row)
            badge.setStyleSheet(queue_badge(state))
            badge.setTextFormat(Qt.TextFormat.PlainText)
            top.addWidget(name)
            top.addWidget(badge)
            top.addStretch()
            v.addLayout(top)
            if detail:
                v.addWidget(detail_label(detail, row))
            self._lay.addWidget(row)
            self._rows.append(row)


class RolesCard(QWidget):
    """Card "Agentes & papéis": nome + papel DECLARADO (agent_roles.json). Rodapé diz a origem; nunca vira telemetria."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frame = QFrame(self)
        self._frame.setObjectName("card")
        self._frame.setStyleSheet(CARD_CSS)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._frame)
        self._lay = QVBoxLayout(self._frame)
        self._lay.setContentsMargins(12, 10, 12, 10)
        self._lay.setSpacing(5)
        self._lay.addWidget(card_title("Agentes & papéis", self, "agents"))
        self._rows: list[QWidget] = []

    def set_roles(self, roles, *, make_logo=None, executed: dict[str, str] | None = None) -> None:
        """`roles` = o que o Felipe DECLARA que cada agente faz. `executed` = o que a coleta MEDE agora (nome -> texto), mostrado
        à parte, em outra cor e sob o papel — papel declarado nunca é apresentado como atividade. `make_logo(nome)` devolve o
        logo do agente (ou None); sem logo a linha fica só com texto."""
        for w in self._rows:
            self._lay.removeWidget(w)
            w.deleteLater()
        self._rows = []
        self._now: dict[str, QLabel] = {}
        for name, role in roles.roles.items():
            row = QWidget(self._frame)
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            logo = make_logo(name) if make_logo else None
            if logo is not None:
                logo.setParent(row)
                h.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(0)
            text = QLabel(f"<b>{_esc(name)}:</b> {_esc(role)}", row)
            text.setTextFormat(Qt.TextFormat.RichText)
            text.setWordWrap(True)
            col.addWidget(text)
            now = QLabel(row)
            now.setTextFormat(Qt.TextFormat.PlainText)
            now.setStyleSheet("color:rgb(120,200,160);font-size:11px")
            now.setVisible(False)
            col.addWidget(now)
            h.addLayout(col, 1)
            self._now[name] = now
            self._lay.addWidget(row)
            self._rows.append(row)
        self.set_executed(executed or {})
        note = {"declarado": f"papéis declarados em {roles.path.name} (não é telemetria)",
                "padrão": f"papéis padrão (sem {roles.path.name})",
                "ilegível": f"{roles.path.name} ilegível ({roles.problem}): usando papéis padrão"}[roles.source]
        foot = QLabel(note, self)
        foot.setTextFormat(Qt.TextFormat.PlainText)
        foot.setWordWrap(True)
        foot.setStyleSheet("color:rgb(154,165,181);font-size:10px")
        foot.setToolTip(str(roles.path))
        self._lay.addWidget(foot)
        self._rows.append(foot)

    def set_executed(self, executed: dict[str, str]) -> None:
        """Atualiza só o "agora:" medido de cada agente (nome sem medição = linha escondida, nada inventado)."""
        for name, label in getattr(self, "_now", {}).items():
            text = executed.get(name, "")
            label.setText(f"agora: {text}" if text else "")
            label.setVisible(bool(text))


def ago(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    if s < 172800:
        return f"{round(s / 3600)} h"
    return f"{round(s / 86400)} d"


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
