"""panel_cards.py — cards de sessão agrupados por estado e medidores de recursos do painel (MISSION-CONTROL-002 MC-R07/R08/R16).

Só apresentação: os dados vêm de `session_views`/`Snapshot`. O grupo diz o que cada sessão PRECISA do Felipe ou do
sistema; "em curso" declarado sem heartbeat cai em "Sem confirmação" (nunca em "Em andamento"), por honestidade (OBS-R2).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from agent_bar.activity import Activity
from agent_bar.cockpit.ui.mission import ResourceMeter, SessionCard, SessionView, effective_state
from agent_bar.gpu_telemetry import STALE_S, GpuView
from agent_bar.host_telemetry import HostSample
from agent_bar.p2s_sessions import P2SView
from agent_bar.session_heartbeats import merge_views
from agent_bar.session_views import to_view

GROUPS: tuple[tuple[str, str], ...] = (
    ("need", "Precisa de atenção"), ("run", "Em andamento"), ("unk", "Sem confirmação"), ("idle", "Concluídas"))
_NEED = {Activity.WAITING_RESOURCE, Activity.WAITING_DEPENDENCY, Activity.RATE_LIMITED, Activity.FAILED, Activity.STALE}
_RUN = {Activity.RUNNING, Activity.BACKGROUND_RUNNING}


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

    def set_views(self, views: list[SessionView], now: float | None = None) -> None:
        t = time.time() if now is None else now
        views = [v for v in views if self.show_done or group_of(effective_state(v)) != "idle"]
        if not self.show_timers:
            views = [dataclasses.replace(v, started=None) for v in views]
        groups = group_sessions(views)
        keep = {v.id for v in views}
        for sid in [i for i in self.cards if i not in keep]:
            w = self.cards.pop(sid)
            self._lay.removeWidget(w)
            w.deleteLater()
        self.empty.setVisible(not views)
        idx = 1
        for key, title in GROUPS:
            items = groups[key]
            head = self.headers.get(key)
            if head is None:
                head = QLabel()
                head.setTextFormat(Qt.TextFormat.PlainText)
                head.setStyleSheet("font-weight:bold;font-size:11px;padding-top:4px")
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


class ResourcesPanel(QWidget):
    """Medidores reais (MC-R16): CPU, RAM, cada disco, GPU (temperatura, VRAM). Sem leitura = 'desconhecido'."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(2)
        self.meters: dict[str, ResourceMeter] = {}
        self._order = ("cpu", "ram")                                          # fixos; discos vêm depois; GPU por último
        self.source = QLabel()
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setWordWrap(True)
        self.source.setStyleSheet("font-size:10px")
        self._lay.addWidget(self.source)

    def _meter(self, key: str, label: str) -> ResourceMeter:
        m = self.meters.get(key)
        if m is None:
            m = ResourceMeter(label, self)
            self.meters[key] = m
            self._lay.addWidget(m)
        return m

    def _reorder(self, keys: list[str]) -> None:
        for i, k in enumerate(keys):
            self._lay.removeWidget(self.meters[k])
            self._lay.insertWidget(i, self.meters[k])

    def set_resources(self, host: HostSample | None, gpu: GpuView | None, now_s: float) -> None:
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
        self._reorder(["cpu", "ram", *sorted(k for k in self.meters if k.startswith("disk:")), "gpu_temp", "gpu_vram"])
        self.source.setText("GPU: sem leitura" if gpu is None else f"GPU via {gpu.source}"
                            + (f" (vencida há {age:.0f} s)" if age is not None and age > STALE_S else ""))
