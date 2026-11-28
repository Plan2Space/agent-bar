"""notifications_tab.py — sino com contador + painel "Notificações" (SPEC P2S-STUDIO-WORKSPACE-UX, F3).

O painel le o Notification Center (mesmo SQLite do Permission Inbox), sincroniza as permissoes a cada atualizacao e
mostra: o que pede acao primeiro, depois as novas, depois o resto; filtros por categoria, estado e data; busca;
agrupamento por sessao; "Abrir" leva a origem (ex.: o pedido na aba Permissoes); "Marcar como lida"/"todas".
Notificacao nativa do Windows e opcional (`native_notify`) e so acontece DEPOIS da linha existir aqui.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from agent_bar.cockpit.notifications import CATEGORIES, NotificationCenter

CATEGORY_TEXT = {"PERMISSION": "Permissão", "AGENT": "Agente", "TASK": "Tarefa", "BUILD": "Build", "RENDER": "Render",
                 "PR_CI": "PR/CI", "ERROR": "Erro", "REVIEW": "Revisão", "HUMAN_APPROVAL": "Aprovação humana", "IMAGE": "Imagem"}
STATE_TEXT = {"NEW": "nova", "READ": "lida", "ACTION_REQUIRED": "pede ação", "RESOLVED": "resolvida",
              "EXPIRED": "expirada", "FAILED": "falhou"}
STATE_COLOR = {"ACTION_REQUIRED": "#ffc233", "NEW": "#4aa8ff", "FAILED": "#ff9a9b", "EXPIRED": "#8f8f98",
               "RESOLVED": "#3ddc84", "READ": "#8f8f98"}
PERIODS = (("Qualquer data", None), ("Últimas 24 h", 86400), ("Últimos 7 dias", 7 * 86400), ("Últimos 30 dias", 30 * 86400))


class OpenOnce:
    """Abre um PR uma vez por gesto: o 2º toque de um duplo clique na MESMA origem, dentro do intervalo de duplo clique
    do sistema, é ignorado (revisão do #232: o refresh do 1º clique recria as linhas, e o 2º toque virava outro clique
    em vez de duplo clique). `clock` injetável para teste."""

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._last: tuple[str, float] | None = None

    def allow(self, key: str) -> bool:
        from PySide6.QtWidgets import QApplication
        now = self.clock()
        window = QApplication.doubleClickInterval() / 1000.0
        if self._last is not None and self._last[0] == key and now - self._last[1] <= window:
            return False
        self._last = (key, now)
        return True


class BellButton(QToolButton):
    """Sino com contador: novas + que pedem acao. Amarelo quando ha acao pendente."""

    def __init__(self) -> None:
        super().__init__()
        from agent_bar.cockpit.ui.theme import qt as Q
        self.setAccessibleName("Notificações")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._badge = self._actions = 0
        Q.manager().on_change(lambda _t: self._paint())                     # o ícone acompanha o tema
        self.set_count(0, 0)

    def set_count(self, badge: int, actions: int) -> None:
        """Ícone SVG (não o emoji, que a fonte pode não ter) + só o número. A cor diz o estado, e a dica diz em
        palavras: nunca só a cor."""
        self._badge, self._actions = badge, actions
        self.setText(str(badge) if badge else "")
        self.setToolTip(f"{actions} pedem ação · {badge - actions} novas" if badge else "Nenhuma notificação nova")
        self._paint()

    def _paint(self) -> None:
        from agent_bar.cockpit.ui.icons import BELL_SVG, svg_icon
        from agent_bar.cockpit.ui.theme import qt as Q
        theme = Q.manager().current
        role = "warning" if self._actions else ("accent" if self._badge else "text_muted")
        self.setIcon(svg_icon(BELL_SVG, theme, role))
        self.setStyleSheet(f"QToolButton{{color:{theme.color(role)};font-weight:bold;padding:4px 8px;border:0}}")


class NotificationsTab(QWidget):
    open_link = Signal(str)

    def __init__(self, center: NotificationCenter, inbox=None, refresh_ms: int = 2000,
                 native_notify: Callable[[str, str], None] | None = None,
                 answer_fn: Callable[[str, str], bool] | None = None,
                 is_open_fn: Callable[[str], bool] = lambda _id: False) -> None:
        super().__init__()
        self.answer_fn = answer_fn                                           # F4b: acoes rapidas de permissao
        self.is_open_fn = is_open_fn
        self.center = center
        self.inbox = inbox
        self.native_notify = native_notify
        self._seen_actions: set[str] = set()
        self.bell = BellButton()
        self.bell.setParent(self)                                            # dono ate a janela coloca no canto das abas
        self.bell.hide()
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.category_box = QComboBox()
        self.category_box.addItem("Todas as categorias", "")
        for c in CATEGORIES:
            self.category_box.addItem(CATEGORY_TEXT[c], c)
        self.state_box = QComboBox()
        for label, value in (("Abertas", "open"), ("Todas", ""), ("Pedem ação", "ACTION_REQUIRED"), ("Resolvidas", "RESOLVED"),
                             ("Expiradas", "EXPIRED"), ("Falhas", "FAILED")):
            self.state_box.addItem(label, value)
        self.period_box = QComboBox()
        for label, secs in PERIODS:
            self.period_box.addItem(label, secs)
        self.search = QLineEdit()
        self.search.setPlaceholderText("buscar…")
        self.group_box = QCheckBox("Agrupar por sessão")
        for w in (self.category_box, self.state_box, self.period_box):
            bar.addWidget(w)
        bar.addWidget(self.search, 2)
        bar.addWidget(self.group_box)
        lay.addLayout(bar)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Quando", "Categoria", "Estado", "Título", "Detalhe"])
        self.tree.setAccessibleName("Notificações")
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(3, 420)                                    # o titulo e o que se le primeiro
        lay.addWidget(self.tree, 1)
        actions = QHBoxLayout()
        self.summary = QLabel("")
        self.open_btn = QPushButton("Abrir origem")
        self.read_btn = QPushButton("Marcar como lida")
        self.all_read_btn = QPushButton("Marcar todas como lidas")
        self.allow_btn = QPushButton("Permitir uma vez")
        self.deny_btn = QPushButton("Negar")
        self.deny_btn.setStyleSheet("color:#ff9a9b")
        actions.addWidget(self.summary, 2)
        for b in (self.allow_btn, self.deny_btn, self.open_btn, self.read_btn, self.all_read_btn):
            actions.addWidget(b)
        lay.addLayout(actions)
        for box in (self.category_box, self.state_box, self.period_box):
            box.currentIndexChanged.connect(lambda _i: self.refresh())
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.group_box.toggled.connect(lambda _b: self.refresh())
        self.open_btn.clicked.connect(self._open)
        self.read_btn.clicked.connect(self._read)
        self.all_read_btn.clicked.connect(lambda: (self.center.mark_all_read(), self.refresh()))
        self._once = OpenOnce()                                              # o 2º toque do duplo clique não reabre
        self.tree.itemClicked.connect(self._clicked)                         # F3: um clique num PR já abre o PR
        self.tree.itemDoubleClicked.connect(self._double_clicked)           # o resto abre no duplo clique
        self.tree.currentItemChanged.connect(lambda _c, _p: self._update_actions())
        self.allow_btn.clicked.connect(lambda: self._answer("allow_once"))
        self.deny_btn.clicked.connect(lambda: self._answer("deny"))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(refresh_ms)
        self.refresh()

    # ------------------------------------------------------------------------------------------------ dados
    def refresh(self) -> None:
        if self.inbox is not None:
            self.inbox.expire_due()
            self.center.sync_permissions(self.inbox)
        self._native_for_new_actions()
        state = self.state_box.currentData()
        states = ["NEW", "ACTION_REQUIRED"] if state == "open" else ([state] if state else [])
        secs = self.period_box.currentData()
        items = self.center.list(categories=[self.category_box.currentData()] if self.category_box.currentData() else [],
                                 states=states, text=self.search.text().strip(),
                                 since=(self.center.clock() - secs) if secs else None)
        keep = self._current_id()
        self.tree.clear()
        self.tree.setRootIsDecorated(self.group_box.isChecked())
        groups: dict[str, QTreeWidgetItem] = {}
        for n in items:
            it = QTreeWidgetItem([time.strftime("%d/%m %H:%M", time.localtime(n.updated_at)), CATEGORY_TEXT.get(n.category, n.category),
                                  STATE_TEXT.get(n.state, n.state), n.title, n.body])
            it.setData(0, Qt.ItemDataRole.UserRole, n.id)
            it.setForeground(2, QBrush(QColor(STATE_COLOR.get(n.state, "#cfcfd4"))))
            if self.group_box.isChecked():
                key = n.session_id or "(sem sessão)"
                if key not in groups:
                    groups[key] = QTreeWidgetItem([key])
                    self.tree.addTopLevelItem(groups[key])
                    groups[key].setExpanded(True)
                groups[key].addChild(it)
            else:
                self.tree.addTopLevelItem(it)
            if n.id == keep:
                self.tree.setCurrentItem(it)
        c = self.center.counts()
        self.bell.set_count(self.center.badge(), c["ACTION_REQUIRED"])
        self.summary.setText(f"{c['ACTION_REQUIRED']} pedem ação · {c['NEW']} novas · {len(items)} na lista")
        self._update_actions()

    def _native_for_new_actions(self) -> None:
        """Opcional: avisa no Windows quando surge acao pendente nova (a linha ja existe no banco)."""
        if self.native_notify is None:
            return
        for n in self.center.list(states=["ACTION_REQUIRED"], limit=50):
            if n.id not in self._seen_actions:
                self._seen_actions.add(n.id)
                try:
                    self.native_notify(n.title, n.body)
                except Exception:                                             # noqa: BLE001 - nativo e opcional
                    pass

    def _permission_id(self) -> str | None:
        nid = self._current_id()
        if not nid:
            return None
        n = self.center.get(nid)
        return n.source.split(":", 1)[1] if n.source.startswith("permission:") else None

    def _update_actions(self) -> None:
        rid = self._permission_id()
        can = bool(rid and self.answer_fn is not None and self.is_open_fn(rid))
        self.allow_btn.setVisible(can)
        self.deny_btn.setVisible(can)

    def _answer(self, choice: str) -> None:
        rid = self._permission_id()
        if rid and self.answer_fn is not None:
            self.answer_fn(rid, choice)
            self.refresh()

    def _current_id(self) -> str | None:
        it = self.tree.currentItem()
        return it.data(0, Qt.ItemDataRole.UserRole) if it is not None else None

    def _read(self) -> None:
        nid = self._current_id()
        if nid:
            self.center.mark_read(nid)
            self.refresh()

    def _is_url(self, item) -> bool:
        nid = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        n = self.center.get(nid) if nid else None
        return n is not None and str(n.link or "").startswith(("http://", "https://"))

    def _clicked(self, item, _col) -> None:
        """Um clique ABRE só quando a origem é um PR (URL do GitHub). Permissão e o resto: um clique só seleciona
        (Permitir/Negar continuam ali); o duplo clique e "Abrir origem" seguem valendo para eles."""
        nid = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if self._is_url(item) and self._once.allow(str(nid)):
            self.tree.setCurrentItem(item)
            self._open()

    def _double_clicked(self, _item, _col) -> None:
        """O 1º toque do duplo clique já abriu o PR (`_clicked`): abrir de novo seria a 2ª aba (revisão do #230). Vale a
        notificação ATUAL (o clique recria as linhas no refresh; a atual é mantida pelo id)."""
        if not self._is_url(self.tree.currentItem()):
            self._open()

    def _open(self) -> None:
        nid = self._current_id()
        if not nid:
            return
        n = self.center.get(nid)
        self.center.mark_read(nid)
        if n.link:
            self.open_link.emit(n.link)
        self.refresh()

    def shutdown(self) -> None:
        self.timer.stop()
