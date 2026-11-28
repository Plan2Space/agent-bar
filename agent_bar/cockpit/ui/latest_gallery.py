"""latest_gallery.py — F2: o Design. "As últimas plantas e as últimas renderizações", mais recentes primeiro, com
miniatura, data e "Abrir no SketchUp" / "Abrir pasta".

- A lista aparece na hora; as miniaturas chegam depois, decodificadas num QThreadPool e entregues por sinal (revisão
  do #231: 120 miniaturas no thread da GUI congelavam a janela por 8,6 s com o disco frio). O thread da GUI só converte
  a QImage pronta em ícone.
- Somente leitura: a lista vem de `latest_designs.scan`. "Abrir no SketchUp" abre uma CÓPIA numa pasta de trabalho
  (o original, inclusive o da evidência, é imutável); "Abrir imagem" e "Abrir pasta" usam o Windows e não escrevem nada.
"""
from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from agent_bar.cockpit import latest_designs as L
from agent_bar.cockpit.ui.theme.qt import style as theme_style

THUMB = QSize(220, 150)
TITLE_CSS = "QLabel{color:@text;font-size:14px;font-weight:600}"
MUTED_CSS = "QLabel{color:@text_muted;font-size:12px}"
LIST_CSS = ("QListWidget{background:@surface;border:1px solid @border;border-radius:@radius;color:@text}"
            "QListWidget::item{padding:6px;border-radius:@radius}"
            "QListWidget::item:selected{background:@selection;color:@text;border:2px solid @accent}")
BTN_CSS = ("QPushButton{color:@text;background:@surface_alt;border:1px solid @border;border-radius:@radius;"
           "padding:4px 12px}QPushButton:hover{background:@hover}QPushButton:disabled{color:@disabled_text}")


def _open_file(path: Path) -> None:
    os.startfile(str(path))                                                  # noqa: S606 - programa padrão do Windows


def _open_folder(path: Path) -> None:
    subprocess.Popen(["explorer", "/select,", str(path)])                    # noqa: S603,S607 - mostra o arquivo


def _when(mtime: float) -> str:
    return time.strftime("%d/%m %H:%M", time.localtime(mtime))


def _read_scaled(path: Path) -> QImage:
    reader = QImageReader(str(path))
    size = reader.size()
    if size.isValid():                                                       # decodifica já reduzida (render é grande)
        reader.setScaledSize(size.scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


def load_thumb(kind: str, path: Path) -> QImage:
    """Roda no POOL, nunca no thread da GUI (QImage pode ser criada fora dele; QPixmap não). Planta: a imagem do
    próprio run; a miniatura embutida no .skp só por último."""
    if kind == "planta":
        preview = L.plant_preview(path)
        img = _read_scaled(preview) if preview is not None else QImage()
        if img.isNull():
            data = L.skp_thumbnail(path)
            img = QImage.fromData(data) if data else QImage()
    else:
        img = _read_scaled(path)
    if img.isNull():
        return img
    return img.scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


class _Results(QObject):
    ready = Signal(int, str, QImage)                                         # geração, caminho, miniatura
    scanned = Signal(int, object)                                            # geração, LatestDesigns
    copied = Signal(object)                                                  # cópia pronta (Path) ou erro (Exception)


class _CopyJob(QRunnable):
    """A cópia do .skp (MBs) para abrir no SketchUp roda no pool, não no thread da GUI (revisão do #231)."""

    def __init__(self, results: _Results, path: Path, base: Path | None) -> None:
        super().__init__()
        self.results, self.path, self.base = results, path, base

    def run(self) -> None:
        try:
            out: object = L.working_copy(self.path, self.base)
        except OSError as exc:
            out = exc
        try:
            self.results.copied.emit(out)
        except RuntimeError:                                                 # a galeria já foi fechada
            pass


class _ScanJob(QRunnable):
    """A varredura (andar as pastas + sha256 dos duplicados, ~0,5 s na 1ª vez) também fica fora do thread da GUI."""

    def __init__(self, results: _Results, gen: int, scan_fn: Callable[[], L.LatestDesigns]) -> None:
        super().__init__()
        self.results, self.gen, self.scan_fn = results, gen, scan_fn

    def run(self) -> None:
        try:
            found = self.scan_fn()
        except Exception as exc:                                             # noqa: BLE001 - vira aviso na tela
            found = L.LatestDesigns(missing=[f"leitura falhou: {exc}"])
        try:
            self.results.scanned.emit(self.gen, found)
        except RuntimeError:                                                 # a galeria já foi fechada
            pass


class _ThumbJob(QRunnable):
    def __init__(self, results: _Results, gen: int, kind: str, path: Path) -> None:
        super().__init__()
        self.results, self.gen, self.kind, self.path = results, gen, kind, path

    def run(self) -> None:
        img = load_thumb(self.kind, self.path)
        try:
            self.results.ready.emit(self.gen, str(self.path), img)           # chega no thread da GUI (fila)
        except RuntimeError:                                                 # a galeria já foi fechada
            pass


class LatestGallery(QWidget):
    def __init__(self, scan_fn: Callable[[], L.LatestDesigns] = L.scan,
                 open_file: Callable[[Path], None] = _open_file,
                 open_folder: Callable[[Path], None] = _open_folder,
                 copies_dir: Path | None = None,
                 open_check: Callable[[Path], None] | None = None) -> None:
        super().__init__()
        self.setObjectName("latestGallery")                                  # fundo do tema: o texto do tema sobre ele
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        theme_style(self, "QWidget#latestGallery{background:@bg}")
        self.scan_fn, self.open_file, self.open_folder = scan_fn, open_file, open_folder
        self.copies_dir = copies_dir
        self.open_check = open_check or self._open_check                     # "Conferir com o PDF" (3D / De cima / PDF)
        self._loaded = False
        self._gen = 0
        self._items: dict[str, QListWidgetItem] = {}
        self.pending = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self._results = _Results(self)
        self._results.ready.connect(self._thumb_ready, Qt.ConnectionType.QueuedConnection)
        self._results.scanned.connect(self._scanned, Qt.ConnectionType.QueuedConnection)
        self._results.copied.connect(self._copied, Qt.ConnectionType.QueuedConnection)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        head = QHBoxLayout()
        self.summary = theme_style(QLabel(""), MUTED_CSS)
        self.summary.setWordWrap(True)
        self.refresh_btn = theme_style(QPushButton("Atualizar"), BTN_CSS)
        self.refresh_btn.clicked.connect(self.refresh)
        head.addWidget(self.summary, 1)
        head.addWidget(self.refresh_btn)
        lay.addLayout(head)
        self.plants, self.open_plant_btn, self.plant_folder_btn = self._section(
            lay, "Últimas plantas", "Abrir no SketchUp", self._open_plant_copy)
        self.open_plant_btn.setToolTip("Abre uma cópia no SketchUp; o arquivo original não é alterado")
        self.check_btn = theme_style(QPushButton("Conferir com o PDF"), BTN_CSS)
        self.check_btn.setToolTip("Vistas 3D, de cima e do PDF, com o que o motor mediu contra o PDF da planta")
        self.check_btn.setEnabled(False)
        self.check_btn.clicked.connect(lambda: self._act(self.plants, self.open_check))
        self.plants.currentItemChanged.connect(lambda cur, _p: self.check_btn.setEnabled(cur is not None))
        self._plant_row.insertWidget(self._plant_row.count() - 2, self.check_btn)
        self.renders, self.open_render_btn, self.render_folder_btn = self._section(
            lay, "Últimos renders", "Abrir imagem", lambda p: self.open_file(p))

    def _section(self, lay: QVBoxLayout, title: str, open_text: str, open_fn: Callable[[Path], None]):
        row = QHBoxLayout()
        if not hasattr(self, "_plant_row"):
            self._plant_row = row                                            # a 1ª seção (plantas) ganha o "Conferir"
        row.addWidget(theme_style(QLabel(title), TITLE_CSS))
        row.addStretch(1)
        open_btn = theme_style(QPushButton(open_text), BTN_CSS)
        folder_btn = theme_style(QPushButton("Abrir pasta"), BTN_CSS)
        row.addWidget(open_btn)
        row.addWidget(folder_btn)
        lay.addLayout(row)
        lst = theme_style(QListWidget(), LIST_CSS)
        lst.setAccessibleName(title)
        lst.setViewMode(QListView.ViewMode.IconMode)
        lst.setIconSize(THUMB)
        lst.setGridSize(QSize(THUMB.width() + 24, THUMB.height() + 76))   # 3 linhas inteiras
        lst.setResizeMode(QListView.ResizeMode.Adjust)
        lst.setMovement(QListView.Movement.Static)
        lst.setWordWrap(True)
        lst.setMinimumHeight(THUMB.height() + 80)
        lay.addWidget(lst, 1)
        open_btn.clicked.connect(lambda: self._act(lst, open_fn))
        folder_btn.clicked.connect(lambda: self._act(lst, self.open_folder))
        lst.itemDoubleClicked.connect(lambda it: open_fn(Path(it.data(L.PATH_ROLE))))
        lst.currentItemChanged.connect(lambda cur, _p: (open_btn.setEnabled(cur is not None),
                                                        folder_btn.setEnabled(cur is not None)))
        open_btn.setEnabled(False)
        folder_btn.setEnabled(False)
        return lst, open_btn, folder_btn

    @staticmethod
    def _act(lst: QListWidget, fn: Callable[[Path], None]) -> None:
        it = lst.currentItem()
        if it is not None:
            fn(Path(it.data(L.PATH_ROLE)))

    def _open_check(self, path: Path) -> None:
        from agent_bar.cockpit.ui.plant_check import open_plant_check
        open_plant_check(path, self.window())

    def _open_plant_copy(self, path: Path) -> None:
        self.pending += 1
        self.summary.setText(f"Preparando uma cópia de {path.name} para abrir no SketchUp…")
        self.pool.start(_CopyJob(self._results, path, self.copies_dir))

    def _copied(self, result) -> None:
        self.pending = max(0, self.pending - 1)
        if isinstance(result, Exception):
            self.summary.setText(f"Não foi possível copiar o arquivo para abrir: {result}")
            return
        self.summary.setText(f"Aberto no SketchUp: uma cópia em {result.parent} (o original não muda).")
        self.open_file(result)

    def showEvent(self, event) -> None:                                      # noqa: N802 - API do Qt
        super().showEvent(event)
        if not self._loaded:                                                 # lê na primeira vez que aparece
            self.refresh()

    def refresh(self) -> None:
        """Volta na hora: a varredura e as miniaturas rodam no pool; a tela se preenche quando elas chegam."""
        self._loaded = True
        self._gen += 1                                                       # resultados de uma leitura antiga: ignorados
        self.pool.clear()
        self._items.clear()
        self.pending = 1                                                     # a varredura
        self.summary.setText("Lendo as pastas de plantas e renders…")
        self.pool.start(_ScanJob(self._results, self._gen, self.scan_fn))

    def _scanned(self, gen: int, found: L.LatestDesigns) -> None:
        if gen != self._gen:
            return
        self.pending = 0
        for lst, items in ((self.plants, found.plants), (self.renders, found.renders)):
            lst.clear()
            seen = [(L.short_label(d.run), d.name.lower()) for d in items]
            for d, (label, name) in zip(items, seen):
                if seen.count((label, name)) > 1:                            # mesmo rótulo E mesmo arquivo: a origem
                    label = f"{label} ({d.origin})"
                text = f"{_when(d.mtime)}\n{label}" if d.kind == "planta" else f"{_when(d.mtime)}\n{label}\n{d.path.stem}"
                it = QListWidgetItem(text)
                it.setData(L.PATH_ROLE, str(d.path))
                it.setToolTip(f"{d.run} ({d.origin})\n{d.name}\n{d.path}")      # o nome completo fica na dica
                lst.addItem(it)
                self._items[str(d.path)] = it
                self.pending += 1
                self.pool.start(_ThumbJob(self._results, self._gen, d.kind, d.path))
        parts = [f"{len(found.plants)} planta(s)" if found.plants else "Nenhuma planta encontrada",
                 f"{len(found.renders)} render(s)" if found.renders else "nenhum render encontrado"]
        where = "; ".join(str(r) for r in found.roots) or "nenhuma pasta configurada"
        text = f"{', '.join(parts)}, os mais recentes primeiro. Lido de: {where}."
        if found.missing:
            text += " Não encontrado: " + "; ".join(found.missing) + "."
        self.summary.setText(text)

    def _thumb_ready(self, gen: int, path: str, img: QImage) -> None:
        if gen != self._gen:
            return
        self.pending = max(0, self.pending - 1)
        it = self._items.get(path)
        if it is not None and not img.isNull():
            it.setIcon(QIcon(QPixmap.fromImage(img)))

    def shutdown(self) -> None:
        """Fecha o pool: nada de miniatura chegando numa galeria fechada."""
        self._gen += 1
        self.pool.clear()
        self.pool.waitForDone(5000)


__all__ = ["LatestGallery", "load_thumb"]
