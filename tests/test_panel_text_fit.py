"""agent-bar #308 (MC-R21): the panel never cuts a text silently.

- A resource meter shows its value whole (the bar gives up room) or with an explicit ellipsis; never clipped mid-number.
- The lock detail goes under the badge and wraps, so a long holder cannot push the column past the panel's edge. The
  detail of the "Filas" card wraps the same way.
- With the demonstration scenarios, in a 720 px panel (the width of the MC-07 captures) and in the normal 900 px one,
  the body is never wider than the visible area and every label fits its card.

Widths are measured with real fonts (the `real_font` fixture): Arial, which is what Qt offscreen resolves the default
font to when QT_QPA_FONTDIR points at the Windows fonts, so the font of the MC-07 captures; and Segoe UI, the app's own
font on Windows. The result is the same with and without that variable.
"""
from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import math
import os
from pathlib import Path

import pytest

from agent_bar import demo_scenarios as D
from agent_bar import host_telemetry as H
from agent_bar import window as W
from agent_bar.cockpit.ui import mission as M
from agent_bar.p2s_sessions import LockRow, P2SView
from agent_bar.panel_cards import WRAP_CHUNK, LocksCard, QueuesCard, ResourcesPanel, soft_breaks
from agent_bar.queues import QueueView
from tests.test_agent_bar import gui  # noqa: F401
from tests.test_bar_narrow_live import _narrow, fix_clock  # noqa: F401

ELLIPSIS = "…"
ZWSP = "\u200b"
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
# (value, limit, unit, age_s): a disk, a larger disk, a stale GPU reading, an unread meter, a plain percentage
VALUES = [(400.4, 976.6, "GB", None), (1234.5, 1907.7, "GB", None), (50.0, 100.0, "°C", 60.0), (None, None, "%", None),
          (100.0, None, "%", None)]
FONTS = {"Arial": "arial.ttf", "Segoe UI": "segoeui.ttf"}
# names longer than the demonstration's 24 characters: a session name with separators, and a run with almost none
LONG_NAMES = ("P2S-S1-A-RENDER-WITH-A-VERY-LONG-SESSION-NAME-2026-12-08", "S" * 60 + "_" + "x" * 30)


@pytest.fixture()
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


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
def real_font(app, fonts, request):
    """The application font for one test: a real one, so that a width measured here is a width on screen."""
    from PySide6.QtGui import QFont, QFontInfo
    old = app.font()
    font = QFont(request.param, 9)
    assert QFontInfo(font).family() == request.param                                    # really that font, not a stand-in
    app.setFont(font)
    try:
        yield request.param
    finally:
        app.setFont(old)


@pytest.mark.parametrize("value", VALUES)
def test_a_meter_value_is_whole_or_ends_in_an_ellipsis_at_every_width(real_font, value):
    m = M.ResourceMeter("D:", icon="disk")
    m.set_value(*value)
    fm = m.fontMetrics()
    full = m.model.text
    roomy = math.ceil(18.0 + 34.0 + m.value_need() + M.METER_MIN_BAR_W) + 60           # a width where the value surely fits
    whole_from = None
    for width in range(m.minimumWidth(), roomy + 1, 3):
        label_w, text_w, text = m.layout_for(width)
        assert fm.horizontalAdvance(text) <= text_w - M.METER_GAP + 1e-6, (width, text)   # what is drawn fits its column
        assert text == full or text.endswith(ELLIPSIS), (width, text)                   # whole, or visibly shortened
        assert width - label_w - text_w >= M.METER_MIN_BAR_W - 1e-6, width              # the bar never disappears
        if text == full and whole_from is None:
            whole_from = width
        assert whole_from is None or text == full, width                                # wider never shortens it again
    assert whole_from is not None and m.layout_for(roomy)[2] == full
    assert full in m.toolTip()                                                          # the whole value stays reachable


def test_a_value_that_cannot_fit_is_elided_never_cut(real_font):
    m = M.ResourceMeter("D:", icon="disk")
    m.set_value(400.4, 976.6, "GB")
    narrow = m.minimumWidth()
    label_w, text_w, text = m.layout_for(narrow)
    assert m.value_need() > narrow - label_w - M.METER_MIN_BAR_W                        # the case under test: it cannot fit
    assert text != m.model.text and text.endswith(ELLIPSIS)
    assert m.fontMetrics().horizontalAdvance(text) <= text_w - M.METER_GAP
    m.resize(narrow, 18)
    assert not m.grab().isNull()                                                        # and it paints


def test_meters_of_one_card_share_the_value_column(real_font):
    r = ResourcesPanel()
    host = H.HostSample(taken_s=1.0, cores=16, cpu_pct=30.0, ram_used_mib=17000.0, ram_total_mib=32768.0,
                        disks=(H.DiskUse("D:\\", 410_000.0, 1_000_000.0),))
    r.set_resources(host, None, 1.0)
    widest = max(m.value_need() for m in r.meters.values())
    assert widest == r.meters["disk:D:\\"].value_need()                                 # the disk line is the wide one
    assert {m.value_w for m in r.meters.values()} == {widest}
    width = math.ceil(18.0 + 60.0 + widest + M.METER_MIN_BAR_W) + 40
    columns = {k: m.layout_for(width) for k, m in r.meters.items()}
    (column,) = {text_w for _, text_w, _ in columns.values()}                           # one value column: bars line up
    assert column >= widest
    assert all(text == r.meters[k].model.text for k, (_, _, text) in columns.items())   # and every value is whole
    alone = M.ResourceMeter("CPU", icon="cpu")                                          # the same "30%" outside the card
    alone.set_value(30.0)
    tight = math.ceil(widest / 0.52) - 1                                                # 52% of it is just short of the wide value
    assert r.meters["cpu"].layout_for(tight)[1] >= widest > alone.layout_for(tight)[1]  # the card's row keeps the shared column
    r.set_resources(H.HostSample(taken_s=2.0, cores=16, cpu_pct=30.0), None, 2.0)       # the disk is gone: the column
    assert "disk:D:\\" not in r.meters                                                  # follows what is shown now
    assert {m.value_w for m in r.meters.values()} == {max(m.value_need() for m in r.meters.values())}
    r.deleteLater()


def test_soft_breaks_only_touch_long_unbroken_runs():
    plain = "Build SKP (DEMONSTRAÇÃO) · há 7 min"
    assert soft_breaks(plain) == plain
    long = "S" * 60 + "_" + "x" * 30
    out = soft_breaks(f"{long} · há 7 min")
    assert out.replace(ZWSP, "") == f"{long} · há 7 min"                               # nothing visible changes
    assert max(len(piece) for word in out.split(" ") for piece in word.split(ZWSP)) <= WRAP_CHUNK


def test_soft_breaks_fall_on_the_separators_of_a_name():
    name = LONG_NAMES[0]
    pieces = soft_breaks(name).split(ZWSP)
    assert "".join(pieces) == name
    assert all(p.endswith("-") for p in pieces[:-1]) and pieces[-1] == "08"            # "2026" is never split in two
    path = "E:\\Claude\\runs\\" + "a" * 30
    assert soft_breaks(path).split(ZWSP) == ["E:", "\\", "Claude\\", "runs\\", "a" * 24, "a" * 6]
    assert soft_breaks("a-b_c.d") == "a-b_c.d"                                          # a short word is left alone


def _locks(holder: str | None) -> LocksCard:
    rows = [] if holder is None else [LockRow("sketchup.lock", holder, NOW - dt.timedelta(minutes=7))]
    card = LocksCard()
    card.set_locks(P2SView(root="x", locks=rows), NOW)
    return card


def test_the_lock_detail_goes_under_the_badge_and_never_widens_the_card(app, real_font):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel
    free = _locks(None)
    floor = free.minimumSizeHint().width()                                              # set by "rótulo: selo" alone
    for holder in ("Build SKP (DEMONSTRAÇÃO)", *LONG_NAMES):
        card = _locks(holder)
        assert card.minimumSizeHint().width() <= floor, holder                         # the detail does not set the width
        card.resize(floor, 400)
        card.show()
        app.processEvents()
        labels = card.findChildren(QLabel)
        (badge,) = [x for x in labels if x.text() == "ocupado"]
        (detail,) = [x for x in labels if x.toolTip() == f"{holder} · há 7 min"]
        assert detail.wordWrap() and detail.text().replace(ZWSP, "") == f"{holder} · há 7 min"   # the whole text is there
        assert detail.mapTo(card, QPoint(0, 0)).y() >= badge.mapTo(card, QPoint(0, badge.height())).y() - 1
        for x in labels:                                                                # nothing past the card's edge
            assert x.mapTo(card, QPoint(x.width(), 0)).x() <= card.width(), (holder, x.text())
        card.close()
        card.deleteLater()
    free.deleteLater()


@pytest.fixture()
def panel(app, real_font, monkeypatch):
    """The bar with its panel, offline, sized as on a screen of `screen_w` logical pixels."""
    from PySide6.QtCore import QEvent

    from agent_bar import geometry as geo
    from agent_bar import settings as cfg
    from agent_bar import window as w
    from agent_bar.core import AppCore
    monkeypatch.setattr(w, "screen_bounds", lambda: [geo.Rect(0, 0, 4000, 1200)])
    settings = cfg.Settings()
    bar = w.Bar(settings, core=AppCore(settings, tray_available=lambda: False))
    bar.worker.snapshot.disconnect(bar.on_snapshot)                                    # no real collection under the fixture
    bar.worker.stop()

    def show(snapshot, screen_w: int):
        monkeypatch.setattr(type(bar.details), "area", lambda self: geo.Rect(0, 0, screen_w, 1400))
        bar.on_snapshot(snapshot)
        bar.details.show()
        bar.details.fit()
        for _ in range(5):
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        return bar.details

    yield show
    bar.details.close()
    bar.close()
    app.processEvents()


@pytest.mark.parametrize("screen_w", [800, 3000])             # 800 -> the 720 px panel of the MC-07 captures; 3000 -> 900 px
@pytest.mark.parametrize("key", sorted(D.SCENARIOS))
def test_no_panel_text_is_cut_in_the_demonstration_scenarios(panel, key, screen_w, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel
    d = panel(D.build(key, tmp_path), screen_w)
    assert d.width() == min(d.WIDTH, screen_w - 80)
    view = d.scroll.viewport()
    assert d.body.width() <= view.width(), (key, d.body.width(), view.width())         # nothing hangs past the right edge
    for name, m in d.resources_panel.meters.items():
        label_w, text_w, text = m.layout_for()
        assert m.fontMetrics().horizontalAdvance(text) <= text_w - M.METER_GAP + 1e-6, (key, name, text)
        assert text == m.model.text or text.endswith(ELLIPSIS), (key, name, text)
        assert text == m.model.text or m.value_need() > m.width() - label_w - M.METER_MIN_BAR_W, (key, name, text)
    for card in (d.roles_card, d.locks_card, d.queues_card, d.resources_card):
        for lab in card.findChildren(QLabel):
            if not lab.isVisibleTo(d) or not lab.text():
                continue
            assert lab.mapTo(view, QPoint(lab.width(), 0)).x() <= view.width(), (key, lab.text())
            if not lab.wordWrap():                                                      # a one-line label holds its text
                assert lab.fontMetrics().horizontalAdvance(lab.text()) <= lab.width() + 1, (key, lab.text())


def _scenario_c_with(name: str, where: str, tmp_path):
    """Scenario C with `name` as the holder of the SketchUp lock, or as the owner of the request waiting for the GPU."""
    base = D.build("C", tmp_path)
    if where == "lock":
        locks = [dataclasses.replace(lk, holder=name) for lk in base.p2s.locks]
        assert locks                                                                    # scenario C holds the SketchUp lock
        return dataclasses.replace(base, p2s=dataclasses.replace(base.p2s, locks=locks))
    gpu = copy.deepcopy(base.queues.gpu)
    assert gpu["waiters"]                                                               # and has one request in the queue
    for waiter in gpu["waiters"]:
        waiter["owner"] = name
    return dataclasses.replace(base, queues=dataclasses.replace(base.queues, gpu=gpu))


@pytest.mark.parametrize("screen_w", [800, 3000])
@pytest.mark.parametrize("name", LONG_NAMES, ids=["with-separators", "almost-unbroken"])
@pytest.mark.parametrize("where", ["lock", "queue"])
def test_a_long_name_never_pushes_the_column_past_the_panel(panel, where, name, screen_w, tmp_path):
    """Scenario C with a longer name than the demonstration's. Before the fix, a 56 character lock holder was enough to
    push the column past the visible area in the normal 900 px panel too, not only in the 720 px one of the captures;
    and a queue owner with no break point did the same through the "Filas" card."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel
    d = panel(_scenario_c_with(name, where, tmp_path), screen_w)
    view = d.scroll.viewport()
    assert d.body.width() <= view.width(), (where, name, d.body.width(), view.width())
    card = d.locks_card if where == "lock" else d.queues_card
    (detail,) = [x for x in card.findChildren(QLabel) if x.toolTip().startswith(name)]
    assert detail.text().replace(ZWSP, "") == detail.toolTip()                          # the whole text is on the card,
    assert detail.mapTo(view, QPoint(detail.width(), 0)).x() <= view.width()            # inside the visible width,
    assert detail.height() >= detail.heightForWidth(detail.width())                     # with room for every wrapped line


def _queues(owner: str) -> QueuesCard:
    card = QueuesCard()
    card.set_queues(QueueView("demonstração", "", 2, 1, 0, 0, {
        "available": True, "hold": None, "oom_cool_off": [],
        "lease": {"owner": owner, "workload": "vray_gpu", "held_s": 420.0},
        "waiters": [{"owner": owner, "workload": "vray_gpu", "reason": "SKETCHUP_BUSY", "queued_s": 420.0}]}))
    return card


def test_the_queue_detail_wraps_and_a_long_owner_never_widens_the_card(app, real_font):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel
    one_piece = _queues("S" * WRAP_CHUNK)                       # the widest text with no break point that a detail can hold
    bound = one_piece.minimumSizeHint().width()
    for owner in (*LONG_NAMES, "S" * 400):
        card = _queues(owner)
        assert card.minimumSizeHint().width() <= bound, (len(owner), card.minimumSizeHint().width(), bound)
        card.resize(bound, 600)
        card.show()
        app.processEvents()
        labels = card.findChildren(QLabel)
        details = [x for x in labels if x.toolTip().startswith(owner)]
        assert len(details) == 2                                                        # the lease and the waiting request
        for detail in details:
            assert detail.wordWrap() and detail.text().replace(ZWSP, "") == detail.toolTip()   # the whole text is there
        for x in labels:                                                                # nothing past the card's edge
            assert x.mapTo(card, QPoint(x.width(), 0)).x() <= card.width(), (len(owner), x.text()[:30])
        card.close()
        card.deleteLater()
    one_piece.deleteLater()


def test_with_the_resources_on_screen_the_bar_is_bar_h_tall(real_font, gui, monkeypatch, tmp_path):  # noqa: F811
    """The bar, in the same real fonts: BAR_H holds the five resource rows (in Segoe UI they used to ask for 82 px)."""
    bar, qapp, _ = gui
    fix_clock(monkeypatch)                        # no relógio real o cenário envelhece e o progresso some
    _narrow(bar, qapp, monkeypatch, 3840, tmp_path)
    assert bar.resources.isVisibleTo(bar) and not bar.resources.hidden_names()
    assert bar.workflow.isVisibleTo(bar) and bar.session_chips                    # a barra medida é a cheia
    assert all(c.isVisibleTo(bar) for c in bar.session_chips.values())
    assert bar.layout().minimumSize().height() <= W.BAR_H, (real_font, bar.layout().minimumSize().height())
    assert bar.height() == W.BAR_H
