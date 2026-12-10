"""Real fonts for the tests that measure widths, shared by the bar and the panel tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

FONTS = {"Arial": "arial.ttf", "Segoe UI": "segoeui.ttf"}


@pytest.fixture(scope="module")
def fonts():
    """The two fonts, available for the whole module. Without QT_QPA_FONTDIR, Qt offscreen on Windows has no font at
    all: every glyph is a box and a measured width is fiction. A family the session already has is used as it is; one
    it lacks is loaded from the Windows font folder, once, and handed back at the end. Once per module, not per test:
    every removal makes Qt read the font folder again and leaves the files of the previous round open (about 46 per
    panel here, against the C runtime's limit of 512 open files)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    _ = QApplication.instance() or QApplication([])
    loaded = []
    for family, file in FONTS.items():
        if family in QFontDatabase.families():
            continue
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / file
        fid = QFontDatabase.addApplicationFont(str(path))
        assert fid >= 0 and family in QFontDatabase.applicationFontFamilies(fid), f"cannot load {family} from {path}"
        loaded.append(fid)
    yield
    for fid in loaded:
        QFontDatabase.removeApplicationFont(fid)


@pytest.fixture(params=sorted(FONTS))
def real_font(fonts, request):
    """The application font for one test: a real one, so that a width measured here is a width on screen."""
    from PySide6.QtGui import QFont, QFontInfo
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    old = app.font()
    font = QFont(request.param, 9)
    assert QFontInfo(font).family() == request.param                                    # really that font, not a stand-in
    app.setFont(font)
    try:
        yield request.param
    finally:
        app.setFont(old)
