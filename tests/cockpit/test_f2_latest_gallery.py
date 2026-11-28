"""F2 (Felipe, 2026-11-28): o Design abre nas últimas plantas e nos últimos renders, mais recentes primeiro, com
miniatura, data e "Abrir no SketchUp" / "Abrir pasta". Somente leitura: abrir é com o programa do Windows; nada é
escrito, copiado ou movido."""
from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_bar.cockpit import latest_designs as L  # noqa: E402

_APP = QApplication.instance() or QApplication([])


def _png(color: str) -> bytes:
    img = QImage(40, 30, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    data = QByteArray()                                                     # referência viva enquanto o buffer escreve
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(data)


def _file(p: Path, mtime: float, data: bytes) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    os.utime(p, (mtime, mtime))
    return p


def _skp(p: Path, mtime: float) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("meta/preview_thumbnail.png", _png("#3366cc"))
    os.utime(p, (mtime, mtime))
    return p


@pytest.fixture
def tree(tmp_path):
    r = tmp_path / "engine"
    old = _skp(r / "suite" / "rc6b" / "planta.skp", 1_800_000_000)
    new = _skp(r / "suite" / "rc7b" / "planta.skp", 1_800_003_600)
    frente = _file(r / "suite" / "rc7b-render" / "renders" / "frente.png", 1_800_003_700, _png("#cc6633"))
    return r, old, new, frente


def wait_thumbs(g, timeout: float = 10.0) -> None:
    """As miniaturas chegam por sinal, de outro thread: espera o pool e entrega os sinais pendentes."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        g.pool.waitForDone(50)
        _APP.processEvents()
        if g.pending == 0:
            return
    raise AssertionError(f"miniaturas pendentes: {g.pending}")


@pytest.fixture
def gallery(tree, tmp_path):
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    root = tree[0]
    opened: list[tuple[str, str]] = []
    g = LatestGallery(scan_fn=lambda: L.scan([root]), open_file=lambda p: opened.append(("arquivo", str(p))),
                      open_folder=lambda p: opened.append(("pasta", str(p))), copies_dir=tmp_path / "copias")
    g.refresh()
    wait_thumbs(g)
    yield g, opened
    g.shutdown()
    g.deleteLater()


def test_plants_and_renders_newest_first_with_thumbnail_and_date(gallery, tree):
    g, _ = gallery
    _root, old, new, frente = tree
    plants = [g.plants.item(i) for i in range(g.plants.count())]
    assert [it.data(L.PATH_ROLE) for it in plants] == [str(new), str(old)]
    first_line, run = plants[0].text().split("\n")
    assert run == "rc7b" and re.fullmatch(r"\d\d/\d\d \d\d:\d\d", first_line)   # data primeiro, depois a execução
    assert not plants[0].icon().isNull()                                     # a miniatura que o SketchUp gravou
    renders = [g.renders.item(i) for i in range(g.renders.count())]
    assert [it.data(L.PATH_ROLE) for it in renders] == [str(frente)] and not renders[0].icon().isNull()


def test_open_in_sketchup_and_open_folder_use_the_selected_plant(gallery, tree):
    g, opened = gallery
    g.plants.setCurrentRow(1)
    g.open_plant_btn.click()
    wait_thumbs(g)                                                            # a cópia roda no pool
    g.plant_folder_btn.click()
    (kind, copy), folder = opened
    assert kind == "arquivo" and Path(copy) != tree[1] and Path(copy).read_bytes() == tree[1].read_bytes()
    assert "copias" in copy and folder == ("pasta", str(tree[1]))              # a pasta mostrada é a do original


def test_a_double_click_opens_the_render(gallery, tree):
    g, opened = gallery
    g.renders.itemDoubleClicked.emit(g.renders.item(0))
    assert opened == [("arquivo", str(tree[3]))]


def test_nothing_found_says_so_and_names_the_folders(tmp_path):
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    g = LatestGallery(scan_fn=lambda: L.scan([tmp_path / "vazio"]), open_file=lambda p: None, open_folder=lambda p: None)
    g.refresh()
    wait_thumbs(g)
    try:
        assert g.plants.count() == 0 and "Nenhuma planta" in g.summary.text() and "vazio" in g.summary.text()
        assert not g.open_plant_btn.isEnabled()
    finally:
        g.shutdown()
        g.deleteLater()


def test_the_design_area_is_the_gallery_and_the_old_review_lives_in_advanced(tmp_path, monkeypatch):
    """Revisão do #231: no Design, nada de combo "Cômodo" vazio, de "fontes ainda não lidas" repetido nem de 3 sub-abas.
    A Revisão visual inteira (cômodo, galeria de revisão, detalhes técnicos) continua a um clique, no Avançado."""
    import sys
    from types import SimpleNamespace

    import agent_bar.cockpit.ui.window as CW
    from agent_bar.cockpit import window_state as WS
    from agent_bar.cockpit.github import GhClient
    from agent_bar.cockpit.profiles import AgentProfile
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    monkeypatch.setenv("AGENT_BAR_COCKPIT_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(CW, "screen_rects", lambda: [WS.Rect(0, 0, 2560, 1400)])
    (tmp_path / "ws").mkdir()
    core = SimpleNamespace(settings=SimpleNamespace(bar_enabled=False, notify_human=True), snap=None, runtime_pin=None,
                           worker=SimpleNamespace(refresh=lambda force=False: None), set_bar_enabled=lambda on: None)
    stub = Path(__file__).with_name("fake_acp_agent.py")
    w = CW.CockpitWindow(gh=GhClient(exe=[sys.executable, str(Path(__file__).with_name("fake_gh.py"))]), repos=["o/r"],
                         workspaces_fn=lambda: [tmp_path / "ws"], core=core,
                         profiles_fn=lambda: [AgentProfile("stub", "Stub", (sys.executable, str(stub)))],
                         window_store=WS.WindowStateStore(tmp_path / "window.json"))
    w.show()
    try:
        w.show_page(w.latest)
        _APP.processEvents()
        assert w.tabs.tabText(1) == "Design" and isinstance(w.tabs.widget(1), LatestGallery)
        assert not w.review.room_box.isVisible()                               # o combo "Cômodo" não está no Design
        assert not w.statusBar().isVisible()                                   # "fontes ainda não lidas" também não
        w.show_page(w.review)                                                  # Avançado → Revisão visual
        _APP.processEvents()
        assert w.current_page() is w.review and w.review.isVisible() and w.statusBar().isVisible()
    finally:
        w.shutdown()
        w.deleteLater()


def test_the_gallery_never_writes_to_the_folders_it_reads(gallery, tree):
    g, _ = gallery
    root = tree[0]
    before = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*") if p.is_file())
    g.refresh()
    g.plants.setCurrentRow(0)
    after = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*") if p.is_file())
    assert before == after


def test_titles_and_summary_are_readable_on_the_gallery_background(gallery):
    """Captura da revisão do #231: títulos e resumo quase invisíveis (texto do tema sobre o fundo padrão do Qt)."""
    from agent_bar.cockpit.ui.theme import qt as Q
    from agent_bar.cockpit.ui.theme.tokens import contrast
    g, _ = gallery
    theme = Q.manager().current
    assert f"background:{theme.bg}" in g.styleSheet().replace(" ", "")
    assert contrast(theme.text, theme.bg) >= 4.5 and contrast(theme.text_muted, theme.bg) >= 4.5


def test_the_gui_thread_never_decodes_an_image_and_the_list_comes_first(tree, tmp_path, monkeypatch):
    """NÃO APROVAR do #231 (MUST 2): as 120 miniaturas eram decodificadas no thread da GUI (8,6 s com disco frio)."""
    import threading

    from agent_bar.cockpit.ui import latest_gallery as LG
    decoded_in: list[bool] = []
    real = LG.load_thumb

    def spy(kind, path):
        decoded_in.append(threading.current_thread() is threading.main_thread())
        return real(kind, path)
    monkeypatch.setattr(LG, "load_thumb", spy)
    g = LG.LatestGallery(scan_fn=lambda: L.scan([tree[0]]), open_file=lambda p: None, open_folder=lambda p: None,
                         copies_dir=tmp_path / "copias")
    scanned_in: list[bool] = []
    g.scan_fn = lambda: (scanned_in.append(threading.current_thread() is threading.main_thread()), L.scan([tree[0]]))[1]
    try:
        g.refresh()
        assert "Lendo" in g.summary.text()                                     # refresh volta na hora
        wait_thumbs(g)
        assert g.plants.count() == 2 and g.renders.count() == 1
        assert scanned_in == [False]                                           # a varredura também fica fora da GUI
        assert decoded_in and not any(decoded_in)                              # nenhuma decodificação no thread da GUI
        assert all(not g.plants.item(i).icon().isNull() for i in range(g.plants.count()))
    finally:
        g.shutdown()
        g.deleteLater()


def test_the_same_skp_under_two_folders_appears_once(tmp_path):
    """SHOULD 1: o mesmo .skp no motor e na evidência aparecia 2x com o mesmo rótulo."""
    engine, evidence = tmp_path / "engine", tmp_path / "evidence"
    a = _skp(engine / "20261123-planta_74_suite_01-rc6b" / "planta.skp", 1_800_000_000)
    b = evidence / "RC6" / "20261123-planta_74_suite_01-rc6b" / "planta.skp"
    b.parent.mkdir(parents=True)
    b.write_bytes(a.read_bytes())
    os.utime(b, (1_800_000_100, 1_800_000_100))
    got = L.scan([engine, evidence])
    assert len(got.plants) == 1


def test_different_files_with_the_same_label_say_where_they_come_from(tmp_path):
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    engine, evidence = tmp_path / "sketchup-mcp-next" / "artifacts", tmp_path / "evidence"
    _skp(engine / "20261123-planta_74_suite_01-rc6b" / "planta.skp", 1_800_000_000)
    other = evidence / "RC6" / "20261123-planta_74_suite_01-rc6b" / "planta.skp"
    other.parent.mkdir(parents=True)
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("meta/preview_thumbnail.png", _png("#00aa00"))             # conteúdo diferente
    g = LatestGallery(scan_fn=lambda: L.scan([engine, evidence]), open_file=lambda p: None,
                      open_folder=lambda p: None, copies_dir=tmp_path / "copias")
    try:
        g.refresh()
        wait_thumbs(g)
        labels = sorted(g.plants.item(i).text().split("\n")[1] for i in range(g.plants.count()))
        assert labels == ["Suíte 01 · RC6b (evidência)", "Suíte 01 · RC6b (motor)"]
    finally:
        g.shutdown()
        g.deleteLater()


def test_open_in_sketchup_never_opens_the_original(tree, tmp_path):
    """SHOULD 2: a evidência é imutável. Abrir no SketchUp abre uma CÓPIA numa pasta de trabalho; o original não muda."""
    opened = []
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    g = LatestGallery(scan_fn=lambda: L.scan([tree[0]]), open_file=opened.append, open_folder=lambda p: None,
                      copies_dir=tmp_path / "copias")
    try:
        g.refresh()
        wait_thumbs(g)
        original = tree[2]
        before = (original.stat().st_mtime_ns, original.read_bytes())
        g.plants.setCurrentRow(0)
        g.plants.itemDoubleClicked.emit(g.plants.item(0))
        wait_thumbs(g)
        assert len(opened) == 1 and opened[0] != original and opened[0].parent == tmp_path / "copias"
        assert (original.stat().st_mtime_ns, original.read_bytes()) == before
    finally:
        g.shutdown()
        g.deleteLater()


def test_renders_of_one_run_do_not_get_an_origin_tag(tmp_path):
    """Captura da revisão do #231: todos os renders do mesmo run ganhavam "(motor)" porque dividiam o rótulo do run."""
    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    root = tmp_path / "sketchup-mcp-next" / "artifacts"
    for i, view in enumerate(("frente", "cama", "painel")):
        _file(root / "20261123-planta_74_suite_01-rc7b-render" / "renders" / f"{view}.png", 1_800_000_000 + i, _png("#884422"))
    g = LatestGallery(scan_fn=lambda: L.scan([root]), open_file=lambda p: None, open_folder=lambda p: None,
                      copies_dir=tmp_path / "copias")
    try:
        g.refresh()
        wait_thumbs(g)
        texts = [g.renders.item(i).text() for i in range(g.renders.count())]
        assert len(texts) == 3 and not any("(motor)" in t for t in texts)
    finally:
        g.shutdown()
        g.deleteLater()


def test_opening_the_same_plant_twice_reuses_one_copy(tmp_path):
    """SHOULD (a) do revisor no #231: as cópias se acumulavam. A cópia leva o sha256 do original no nome; o mesmo
    arquivo reabre a MESMA cópia (nada é apagado: a cópia pode ter alterações do Felipe)."""
    a = _skp(tmp_path / "eng" / "20261123-planta_74_suite_01-rc7b" / "planta.skp", 1_800_000_000)
    first = L.working_copy(a, tmp_path / "copias")
    again = L.working_copy(a, tmp_path / "copias")
    assert first == again and len(list((tmp_path / "copias").iterdir())) == 1
    b = _file(tmp_path / "eng" / "20261123-planta_74_suite_01-rc6b" / "planta.skp", 1_800_000_000, b"outro")
    assert L.working_copy(b, tmp_path / "copias") != first                     # outro conteúdo: outra cópia


def test_the_copy_runs_off_the_gui_thread_and_then_opens(tree, tmp_path, monkeypatch):
    """SHOULD (b) do revisor no #231: o copy2 rodava no thread da GUI (um .skp tem MBs)."""
    import threading

    from agent_bar.cockpit.ui.latest_gallery import LatestGallery
    copied_in: list[bool] = []
    real = L.working_copy

    def spy(path, base=None):
        copied_in.append(threading.current_thread() is threading.main_thread())
        return real(path, base)
    monkeypatch.setattr(L, "working_copy", spy)
    opened: list[Path] = []
    g = LatestGallery(scan_fn=lambda: L.scan([tree[0]]), open_file=opened.append, open_folder=lambda p: None,
                      copies_dir=tmp_path / "copias")
    try:
        g.refresh()
        wait_thumbs(g)
        g.plants.setCurrentRow(0)
        g.open_plant_btn.click()
        wait_thumbs(g)
        assert copied_in == [False] and len(opened) == 1 and opened[0].parent == tmp_path / "copias"
    finally:
        g.shutdown()
        g.deleteLater()
