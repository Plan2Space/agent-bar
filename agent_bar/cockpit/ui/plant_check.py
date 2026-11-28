"""plant_check.py — "Conferir com o PDF": a pré-visualização de uma planta com o alternador 3D / De cima / PDF e, no
PDF, o que o motor mediu ao lado da imagem (pedido do Felipe, 2026-11-28: "pra gente ter certeza que o motor tá
calculando tudo corretamente de acordo com o PDF da planta").

Somente leitura (run_check.load). A leitura roda fora do thread da GUI. Vista sem arquivo fica indisponível com o
motivo na dica; run sem relatório diz isso em vez de mostrar uma tabela vazia. O resultado de cada item é a PALAVRA
PASS/FAIL (a cor só reforça). O veredito visual continua sendo do Felipe.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QBrush, QColor, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from agent_bar.cockpit import run_check as RC
from agent_bar.cockpit.ui.theme import qt as Q
from agent_bar.cockpit.ui.theme.qt import style as theme_style

VIEWS = (("3d", "3D"), ("top", "De cima"), ("pdf", "PDF"), ("medidas", "Medidas"))
HEADER = ("Item", "Esperado", "SketchUp", "Desvio", "Tolerância", "Origem", "Resultado")
TECH_HEADER = ("Item", "Esperado", "SketchUp", "Desvio", "Tolerância", "Resultado")
EXPECTED_TIP = ("Valor do plano que o motor seguiu: veio do PDF ou foi assumido. Ver a coluna Origem (decision_registry "
                "do run); vazia = o registro não diz.")
PART_WORD = {"wall": "parede", "walls": "paredes", "opening": "abertura", "openings": "aberturas", "floor": "piso",
             "floors": "pisos"}


def item_name(check_id: str) -> str:
    """"opening.door_o002.width" -> "abertura · door_o002 · width" (sem o id do cômodo, que se repete em todas)."""
    head, *rest = check_id.split(".")
    rest = [r for r in rest if not r.startswith("planta_")]
    return " · ".join([PART_WORD.get(head, head), *rest])


def _br(v: float, digits: int = 2) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def human_values(row: RC.Row) -> tuple[str, str, str, str]:
    """Esperado, medido, desvio e tolerância para quem lê: metros com vírgula (área em m²), desvio em mm."""
    unit = "m²" if row.name.startswith("Área") else "m"
    exp = f"{_br(row.exp_m)} {unit}" if row.exp_m is not None else row.expected
    meas = f"{_br(row.meas_m)} {unit}" if row.meas_m is not None else row.measured
    if row.exp_m is None or row.meas_m is None:
        dev = row.deviation
    elif unit == "m":
        dev = f"{_br(abs(row.meas_m - row.exp_m) * 1000, 1)} mm"
    else:
        dev = f"{_br(abs(row.meas_m - row.exp_m), 3)} m²"
    try:
        if not row.tolerance:
            tol = ""
        elif unit == "m":
            tol = f"± {_br(float(row.tolerance) * 1000, 0)} mm"
        else:
            tol = f"± {_br(float(row.tolerance), 3)} m²"
    except ValueError:
        tol = row.tolerance
    return exp, meas, dev, tol


KIND_WORD = {"drywall": "Drywall", "falhou": "Falhou", "aviso": "Aviso", "registro": "Origem dos valores"}
BTN_CSS = ("QPushButton{color:@text;background:@surface_alt;border:1px solid @border;padding:4px 14px}"
           "QPushButton:checked{background:@selection;border:2px solid @accent;font-weight:600}"
           "QPushButton:disabled{color:@disabled_text}")


class _Loaded(QObject):
    done = Signal(object)


class _LoadJob(QRunnable):
    def __init__(self, sink: _Loaded, fn: Callable[[], RC.RunCheck]) -> None:
        super().__init__()
        self.sink, self.fn = sink, fn

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:                                             # noqa: BLE001 - vira aviso na tela
            result = exc
        try:
            self.sink.done.emit(result)
        except RuntimeError:                                                 # o diálogo já foi fechado
            pass


class PlantCheckDialog(QDialog):
    def __init__(self, skp: Path, check_fn: Callable[[], RC.RunCheck] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Conferir com o PDF — {skp.parent.name}")
        self.resize(1280, 760)
        self.check: RC.RunCheck | None = None
        self.current = "3d"
        theme_style(self, "QDialog{background:@bg}QLabel{color:@text}")
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.title = QLabel(skp.parent.name)
        self.title.setStyleSheet("font-size:14px;font-weight:600")
        bar.addWidget(self.title, 1)
        self.view_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, text in VIEWS:
            b = theme_style(QPushButton(text), BTN_CSS)
            b.setCheckable(True)
            b.setEnabled(False)
            b.clicked.connect(lambda _c=False, k=key: self.show_view(k))
            group.addButton(b)
            bar.addWidget(b)
            self.view_buttons[key] = b
        lay.addLayout(bar)
        body = QHBoxLayout()
        self.image = QLabel("Lendo o run…")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image.setMinimumSize(480, 360)
        body.addWidget(self.image, 3)
        self.side = QWidget()
        sl = QVBoxLayout(self.side)
        sl.setContentsMargins(0, 0, 0, 0)
        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        sl.addWidget(self.verdict)
        self.table = self._make_table(HEADER, (0, 74, 74, 62, 66, 62, 62), "Medido: esperado × SketchUp")
        self.table.horizontalHeaderItem(1).setToolTip(EXPECTED_TIP)
        sl.addWidget(self.table, 3)
        self.tech_btn = QPushButton("Detalhes técnicos")                      # o resto, recolhido
        self.tech_btn.setCheckable(True)
        self.tech_table = self._make_table(TECH_HEADER, (0, 84, 84, 70, 70, 62), "Detalhes técnicos")
        self.tech_table.horizontalHeaderItem(1).setToolTip(EXPECTED_TIP)
        self.tech_table.setVisible(False)
        self.tech_btn.toggled.connect(self.tech_table.setVisible)
        sl.addWidget(self.tech_btn)
        sl.addWidget(self.tech_table, 2)
        sl.addWidget(QLabel("Para conferir"))
        self.to_check = QListWidget()
        self.to_check.setWordWrap(True)
        self.to_check.setAccessibleName("Para conferir")
        sl.addWidget(self.to_check, 1)
        body.addWidget(self.side, 2)
        self.side.setVisible(False)
        lay.addLayout(body, 1)
        self.pool = QThreadPool(self)
        self._sink = _Loaded(self)
        self._sink.done.connect(self._loaded, Qt.ConnectionType.QueuedConnection)
        self.pool.start(_LoadJob(self._sink, check_fn or (lambda: RC.load(skp))))

    # ------------------------------------------------------------------------------------------------ dados
    def _loaded(self, result) -> None:
        if isinstance(result, Exception):
            self.image.setText(f"Não foi possível ler o run: {result}")
            return
        self.check = result
        for key, b in self.view_buttons.items():
            view = result.views.get(key, RC.View(None, "vista desconhecida"))
            b.setEnabled(view.path is not None)
            b.setToolTip(str(view.path) if view.path else view.why)
        self._fill_side(result)
        first = next((k for k, _t in VIEWS if result.views.get(k, RC.View(None)).path), None)
        if first is None:
            self.image.setText("Este run não tem nenhuma imagem (3D, de cima ou do PDF).")
            return
        self.show_view(first)

    def _fill_side(self, check: RC.RunCheck) -> None:
        theme = Q.manager().current
        rows = sorted(check.measured, key=lambda r: (r.ok, r.id))              # o que falhou primeiro
        failed = sum(not r.ok for r in rows)
        if check.measured:
            self.verdict.setText(f"SketchUp reaberto × valor esperado do plano: {check.verdict or '?'} · {failed} de "
                                 f"{len(rows)} itens fora da tolerância · fonte: {check.report_source}")
        else:
            self.verdict.setText(check.report_why or "Nada medido para mostrar.")
        human = [r for r in rows if r.name or not r.ok]                       # o que falhou aparece mesmo se técnico
        tech = [r for r in rows if not r.name]

        def put(table: QTableWidget, r: int, cells: tuple[str, ...], tip0: str, ok: bool) -> None:
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(tip0 if c == 0 else text)
                if c == len(cells) - 1:
                    it.setForeground(QBrush(QColor(theme.success if ok else theme.danger)))
                table.setItem(r, c, it)
        self.table.setRowCount(len(human))
        for r, row in enumerate(human):
            exp, meas, dev, tol = human_values(row)
            put(self.table, r, (row.name or item_name(row.id), exp, meas, dev, tol, row.origin or "—",
                                "PASS" if row.ok else "FAIL"), row.id, row.ok)
        self.tech_table.setRowCount(len(tech))
        for r, row in enumerate(tech):
            put(self.tech_table, r, (item_name(row.id), row.expected, row.measured, row.deviation, row.tolerance,
                                     "PASS" if row.ok else "FAIL"), row.id, row.ok)
        self.tech_btn.setText(f"Detalhes técnicos ({len(tech)})")
        self.to_check.clear()
        for kind, text in check.to_check:
            self.to_check.addItem(f"{KIND_WORD.get(kind, kind)}: {text}")

    @staticmethod
    def _make_table(header: tuple[str, ...], widths: tuple[int, ...], name: str) -> QTableWidget:
        t = QTableWidget(0, len(header))
        t.setHorizontalHeaderLabels(list(header))
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hdr = t.horizontalHeader()                                           # números com largura fixa; o longo é
        for c, width in enumerate(widths):                                   # cortado e fica inteiro na dica
            if c:
                hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
                t.setColumnWidth(c, width)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setAccessibleName(name)
        return t

    # ------------------------------------------------------------------------------------------------ vistas
    def show_view(self, key: str) -> None:
        if self.check is None:
            return
        view = self.check.views.get(key, RC.View(None))
        if view.path is None:
            return
        self.current = key
        self.view_buttons[key].setChecked(True)
        self.side.setVisible(key == "pdf")                                    # o medido fica ao lado do PDF
        if key == "medidas":                                                  # desenhada aqui, dos JSONs do run
            from agent_bar.cockpit.ui.plan_render import render
            size = self.image.size()
            img = render(self.check.plan, size.expandedTo(QSize(640, 480)))
        else:
            img = QImageReader(str(view.path)).read()
        self._pixmap = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        self._fit()

    def _fit(self) -> None:
        pm = getattr(self, "_pixmap", None)
        if pm is None or pm.isNull():
            self.image.setText("imagem ilegível")
            return
        self.image.setPixmap(pm.scaled(self.image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event) -> None:                                     # noqa: N802 - API do Qt
        super().resizeEvent(event)
        self._fit()

    def shutdown(self) -> None:
        self.pool.clear()
        self.pool.waitForDone(5000)

    def closeEvent(self, event) -> None:                                      # noqa: N802 - API do Qt
        self.shutdown()
        super().closeEvent(event)


def open_plant_check(skp: Path, parent: QWidget | None = None) -> PlantCheckDialog:
    dlg = PlantCheckDialog(skp, parent=parent)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dlg.show()
    return dlg


__all__ = ["PlantCheckDialog", "open_plant_check"]
