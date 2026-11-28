"""A pré-visualização da planta com "3D / De cima / PDF" e, no PDF, o medido ao lado (pedido do Felipe, 2026-11-28)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_bar.cockpit import run_check as RC  # noqa: E402

_APP = QApplication.instance() or QApplication([])


def _png(p: Path, color: str) -> Path:
    img = QImage(60, 40, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(bytes(data))
    return p


def _check(tmp_path, with_top=True) -> RC.RunCheck:
    three_d = _png(tmp_path / "preview.png", "#3366cc")
    top = _png(tmp_path / "views" / "top.png", "#00aa00") if with_top else None
    pdf = _png(tmp_path / "views" / "pdf_x_skp.png", "#aa0000")
    return RC.RunCheck(
        "20261123-planta_74_suite_01-rc6b", [tmp_path],
        {"3d": RC.View(three_d), "top": RC.View(top, "" if top else "o run não tem vista de cima (views/top.png)"),
         "pdf": RC.View(pdf)},
        verdict="FAIL", report_source=tmp_path / "validation_report.json",
        measured=[RC.Row("wall.w00.thickness", "0.15", "0.1504", "0.0004", "0.001", True),
                  RC.Row("opening.door_o002.width", "0.8", "0.78", "0.02", "0.001", False)],
        to_check=[("drywall", "parede w030 de drywall (hachura do PDF) em volta do shaft: conferir este canto"),
                  ("registro", "242 valores assumidos, não medidos no PDF")])


def _wait(dlg, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and dlg.check is None:
        dlg.pool.waitForDone(20)
        _APP.processEvents()
    assert dlg.check is not None


def test_the_switch_offers_only_the_views_the_run_has_and_says_why_otherwise(tmp_path):
    from agent_bar.cockpit.ui.plant_check import PlantCheckDialog
    check = _check(tmp_path, with_top=False)
    dlg = PlantCheckDialog(Path("x.skp"), check_fn=lambda: check)
    try:
        _wait(dlg)
        assert [b.text() for b in dlg.view_buttons.values()] == ["3D", "De cima", "PDF", "Medidas"]
        assert not dlg.view_buttons["medidas"].isEnabled()                    # sem geometry_report: sem cotas
        assert dlg.view_buttons["3d"].isEnabled() and dlg.view_buttons["pdf"].isEnabled()
        top = dlg.view_buttons["top"]
        assert not top.isEnabled() and "views/top.png" in top.toolTip()           # sem arquivo: indisponível, com motivo
        assert dlg.current == "3d" and not dlg.image.pixmap().isNull()
    finally:
        dlg.shutdown()
        dlg.deleteLater()


def test_the_pdf_view_shows_the_measured_table_and_what_to_check_beside_the_image(tmp_path):
    from agent_bar.cockpit.ui.plant_check import PlantCheckDialog
    dlg = PlantCheckDialog(Path("x.skp"), check_fn=lambda: _check(tmp_path))
    try:
        _wait(dlg)
        assert not dlg.side.isVisible() or dlg.current != "3d"
        dlg.view_buttons["pdf"].click()
        _APP.processEvents()
        assert dlg.current == "pdf" and dlg.side.isVisibleTo(dlg)
        t = dlg.table
        header = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
        assert header == ["Item", "PDF", "SketchUp", "Desvio", "Tolerância", "Resultado"]
        rows = [[t.item(r, c).text() for c in range(t.columnCount())] for r in range(t.rowCount())]
        assert ["abertura · door_o002 · width", "0.8", "0.78", "0.02", "0.001", "FAIL"] in rows   # palavra, não só cor
        assert rows[0][0] == "abertura · door_o002 · width" and t.item(0, 0).toolTip() == "opening.door_o002.width"
        assert "FAIL" in dlg.verdict.text() and "1 de 2" in dlg.verdict.text()
        items = [dlg.to_check.item(i).text() for i in range(dlg.to_check.count())]
        assert any("w030" in s for s in items) and any("242 valores assumidos" in s for s in items)
        dlg.view_buttons["3d"].click()
        assert not dlg.side.isVisibleTo(dlg)                                   # o medido só ao lado do PDF
    finally:
        dlg.shutdown()
        dlg.deleteLater()


def test_a_run_without_report_says_so_instead_of_an_empty_table(tmp_path):
    from agent_bar.cockpit.ui.plant_check import PlantCheckDialog
    check = _check(tmp_path)
    check.measured, check.verdict, check.report_why = [], "", "o run não tem validation_report.json: nada medido para mostrar"
    dlg = PlantCheckDialog(Path("x.skp"), check_fn=lambda: check)
    try:
        _wait(dlg)
        dlg.view_buttons["pdf"].click()
        assert "validation_report.json" in dlg.verdict.text() and dlg.table.rowCount() == 0
    finally:
        dlg.shutdown()
        dlg.deleteLater()


def test_the_gallery_has_a_check_with_the_pdf_button_for_the_selected_plant(tmp_path):
    import zipfile

    from agent_bar.cockpit import latest_designs as L
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    skp = tmp_path / "engine" / "20261123-planta_74_suite_01-rc6b" / "planta.skp"
    skp.parent.mkdir(parents=True)
    with zipfile.ZipFile(skp, "w") as z:
        z.writestr("meta/preview_thumbnail.png", b"")
    opened: list[Path] = []
    g = LatestGallery(scan_fn=lambda: L.scan([tmp_path / "engine"]), open_file=lambda p: None,
                      open_folder=lambda p: None, copies_dir=tmp_path / "copias", open_check=opened.append)
    try:
        g.refresh()
        end = time.monotonic() + 5
        while time.monotonic() < end and g.pending:
            g.pool.waitForDone(20)
            _APP.processEvents()
        assert not g.check_btn.isEnabled()
        g.plants.setCurrentRow(0)
        assert g.check_btn.isEnabled() and g.check_btn.text() == "Conferir com o PDF"
        g.check_btn.click()
        assert opened == [skp]
    finally:
        g.shutdown()
        g.deleteLater()
