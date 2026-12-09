"""MC-03: panel cards group by honest state; resource meters show only what was read."""
import pytest

from agent_bar import gpu_telemetry as G
from agent_bar import host_telemetry as H
from agent_bar.activity import Activity
from agent_bar.cockpit.ui.mission import SessionView
from agent_bar.panel_cards import ResourcesPanel, SessionsPanel, group_of, group_sessions


def _v(i, st, **kw):
    return SessionView(id=i, name=i, state=st, **kw)


def test_group_of_never_puts_declared_running_without_heartbeat_under_running():
    assert group_of(Activity.UNKNOWN) == "unk"
    assert group_of(Activity.WAITING_DEPENDENCY) == "need" and group_of(Activity.RUNNING) == "run"
    assert group_of(Activity.IDLE) == "idle" and group_of(Activity.FAILED) == "need"


def test_stale_heartbeat_moves_a_running_session_to_attention():
    g = group_sessions([_v("a", Activity.RUNNING, heartbeat_age_s=9999.0), _v("b", Activity.RUNNING, heartbeat_age_s=1.0)])
    assert [v.id for v in g["need"]] == ["a"] and [v.id for v in g["run"]] == ["b"]


def test_sessions_panel_headers_cards_and_reuse(qtbot=None):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    p = SessionsPanel()
    p.show_done = True
    p.set_views([_v("a", Activity.WAITING_DEPENDENCY), _v("b", Activity.UNKNOWN)])
    assert set(p.cards) == {"a", "b"} and p.headers["need"].text() == "Precisa de atenção (1)"
    assert not p.headers["need"].isHidden() and p.headers["run"].isHidden() and p.empty.isHidden()
    first = p.cards["a"]
    p.set_views([_v("a", Activity.IDLE)])
    assert p.cards["a"] is first and "b" not in p.cards and not p.headers["idle"].isHidden()
    p.set_views([])
    assert not p.empty.isHidden() and p.cards == {}
    p.deleteLater()


def test_resources_panel_unknown_is_not_zero():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    r = ResourcesPanel()
    r.set_resources(None, None, 1.0)
    assert r.meters["cpu"].model.text == "desconhecido" and r.meters["gpu_temp"].model.fraction is None
    assert r.source.text() == "GPU: sem leitura"
    host = H.HostSample(taken_s=1.0, cpu_pct=50.0, ram_used_mib=2048.0, ram_total_mib=4096.0,
                        disks=(H.DiskUse("E:\\", 500.0, 1000.0),))
    gpu = G.GpuView(G.SMI_LABEL, 1.0, temp_c=60.0, vram_used_mib=1024.0, vram_total_mib=4096.0)
    r.set_resources(host, gpu, 2.0)
    assert r.meters["cpu"].model.text == "50%" and "2 / 4 GB" in r.meters["ram"].model.text and "disk:E:\\" in r.meters
    r.set_resources(host, gpu, 30.0)                                       # GPU vencida
    assert r.meters["gpu_temp"].model.fraction is None and "vencida" in r.source.text()
    r.deleteLater()


def test_vanished_disk_meter_is_removed_and_order_is_stable():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    r = ResourcesPanel()
    gpu = G.GpuView(G.SMI_LABEL, 1.0, temp_c=60.0)
    r.set_resources(None, gpu, 1.0)                                         # GPU antes do host
    host = H.HostSample(taken_s=1.0, cpu_pct=10.0, disks=(H.DiskUse("E:\\", 1.0, 2.0), H.DiskUse("I:\\", 1.0, 2.0)))
    r.set_resources(host, gpu, 1.0)
    order = [r._lay.itemAt(i).widget() for i in range(r._lay.count())]
    keys = [k for w in order for k, m in r.meters.items() if m is w]
    assert keys == ["cpu", "gpu_temp", "gpu_vram", "ram", "disk:E:\\", "disk:I:\\"]        # CPU, GPU, VRAM, RAM, then C:/E: first
    assert r.meters["disk:I:\\"].isHidden() and r.more.text() == "▸ Outras unidades (1)"       # other drives start collapsed
    r._toggle_more()
    assert not r.meters["disk:I:\\"].isHidden() and r.more.text() == "▾ Outras unidades (1)"
    r.set_resources(H.HostSample(taken_s=2.0, disks=(H.DiskUse("E:\\", 1.0, 2.0),)), gpu, 1.0)
    assert "disk:I:\\" not in r.meters
    r.deleteLater()


def test_done_group_is_hidden_unless_asked():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    p = SessionsPanel()
    p.set_views([_v("a", Activity.IDLE), _v("b", Activity.UNKNOWN)])
    assert set(p.cards) == {"b"}
    p.show_done = True
    p.set_views([_v("a", Activity.IDLE), _v("b", Activity.UNKNOWN)])
    assert set(p.cards) == {"a", "b"}
    p.deleteLater()


def test_old_checkpoint_only_sessions_collapse_into_one_history_line():
    import dataclasses

    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    p = SessionsPanel()
    old = dataclasses.replace(_v("old", Activity.UNKNOWN), source="checkpoint", updated_age_s=3 * 86400.0)
    fresh = dataclasses.replace(_v("new", Activity.UNKNOWN), source="checkpoint", updated_age_s=3600.0)
    beat = dataclasses.replace(_v("hb", Activity.RUNNING), source="heartbeat", heartbeat_age_s=5.0)
    p.set_views([old, fresh, beat])
    assert set(p.cards) == {"new", "hb"}
    assert p.history.text() == "▸ Histórico (1)" and not p.history.isHidden()      # collapsed: one clickable line
    p._toggle_history()
    assert set(p.cards) == {"old", "new", "hb"} and p.history.text() == "▾ Histórico (1)"
    p._toggle_history()
    assert set(p.cards) == {"new", "hb"}
    p.set_views([fresh])
    assert p.history.isHidden()
    p.deleteLater()


def test_resource_meters_carry_an_icon_and_every_icon_paints():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    r = ResourcesPanel()
    r.set_resources(None, None, 1.0)
    assert {k: m.icon for k, m in r.meters.items()} == {"cpu": "cpu", "ram": "ram", "gpu_temp": "gpu", "gpu_vram": "vram"}
    m = r.meters["gpu_temp"]
    m.resize(260, 18)
    for kind in ("cpu", "ram", "disk", "gpu", "vram"):
        m.icon = kind
        m.grab()                                                              # paints without raising
    r.deleteLater()


def test_group_header_and_lock_badge_keep_their_color_under_a_light_theme_with_the_bridge():
    """Rotulo criado sem pai e tratado como janela pela ponte do tema: ganhava o QSS global (texto marrom sobre preto)."""
    from PySide6.QtWidgets import QApplication, QLabel

    from agent_bar.cockpit.ui.theme import catalog
    from agent_bar.cockpit.ui.theme.qt import manager
    from agent_bar.panel_cards import LocksCard
    QApplication.instance() or QApplication([])
    previous = manager().current
    light = catalog.get("terracotta")
    manager().apply(light)
    try:
        p = SessionsPanel()
        p.set_views([_v("a", Activity.WAITING_DEPENDENCY)])
        lk = LocksCard()
        lk.set_locks(None)
        badge = [x for x in lk.findChildren(QLabel) if x.text() == "sem leitura"][0]
        assert "rgb(255,194,51)" in p.headers["need"].styleSheet() and light.color("bg") not in p.headers["need"].styleSheet()
        assert light.color("bg") not in badge.styleSheet() and "QWidget" not in badge.styleSheet()
        p.deleteLater()
        lk.deleteLater()
    finally:
        manager().apply(previous)                                              # palette/fonte/tema de volta: nao vaza para os outros testes
        manager().close()


def test_card_titles_and_banner_paint_a_glyph_next_to_the_text():
    """Icones vetoriais (referencia): cada titulo de card e o banner desenham pixels claros no canto esquerdo."""
    from PySide6.QtWidgets import QApplication

    from agent_bar.cockpit.ui.mission import TitleIcon
    from agent_bar.panel_cards import LocksCard, RolesCard
    QApplication.instance() or QApplication([])
    for card in (RolesCard(), LocksCard()):
        card.resize(320, 200)
        card.show()
        icons = card.findChildren(TitleIcon)
        assert len(icons) == 1
        img = icons[0].grab().toImage()
        lit = sum(1 for x in range(16) for y in range(16) if img.pixelColor(x, y).alpha() > 0 and
                  img.pixelColor(x, y).lightness() > 60)
        assert lit > 6, (type(card).__name__, lit)
        card.deleteLater()


def _qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_empty_left_column_states_measured_facts_not_invented_ones():
    import dataclasses
    _qapp()
    p = SessionsPanel()
    old = dataclasses.replace(_v("old", Activity.UNKNOWN), source="checkpoint", updated_age_s=3 * 86400.0)
    p.set_views([old])
    text = p.empty.text()
    assert not p.empty.isHidden() and "Nenhuma sessão ativa agora" in text
    assert "última atividade registrada há 3 d" in text and "1 no histórico" in text
    p.set_views([])
    assert p.empty.text() == "Nenhuma sessão ativa agora"                          # nothing measured: no age is made up
    p.set_views([_v("a", Activity.RUNNING, heartbeat_age_s=2.0)])
    assert p.empty.isHidden()
    p.deleteLater()


def test_last_activity_age_looks_at_hidden_finished_sessions_too():
    _qapp()
    p = SessionsPanel()                                                            # show_done = False: finished sessions are hidden
    done = _v("done", Activity.IDLE, heartbeat_age_s=300.0)
    old = __import__("dataclasses").replace(_v("old", Activity.UNKNOWN), source="checkpoint", updated_age_s=3 * 86400.0)
    p.set_views([done, old])
    assert "última atividade registrada há 5 min" in p.empty.text()                # not "há 3 d" from the old checkpoint
    p.deleteLater()


def test_role_logos_draw_only_the_logo_without_a_connection_seal():
    from agent_bar.window import Details
    _qapp()
    icon = Details._role_logo("Claude")
    assert icon is not None and icon.seal is False
    assert Details._role_logo("SketchUp / V-Ray") is None


def test_expanded_history_respects_hidden_timers(monkeypatch):
    import dataclasses

    from agent_bar import panel_cards as PC
    _qapp()
    seen = []
    real = PC.SessionCard.update_view
    monkeypatch.setattr(PC.SessionCard, "update_view", lambda self, v, t: (seen.append(v.started), real(self, v, t))[1])
    p = SessionsPanel()
    p.show_timers = False
    old = dataclasses.replace(_v("old", Activity.UNKNOWN, started=1000.0), source="checkpoint", updated_age_s=3 * 86400.0)
    p.set_views([old])
    p._toggle_history()
    assert set(p.cards) == {"old"} and seen and all(s is None for s in seen)         # MC-R20: no clock for a hidden-timer panel
    p.show_timers = True
    p.set_views([old])
    assert seen[-1] == 1000.0
    p.deleteLater()


def test_roles_card_keeps_declared_role_and_measured_state_apart_and_draws_logos():
    from PySide6.QtWidgets import QLabel

    from agent_bar.agent_roles import Roles
    from agent_bar.panel_cards import RolesCard
    _qapp()
    made = []

    def logo(name):
        if name == "SketchUp / V-Ray":
            return None
        w = QLabel(name)
        made.append(name)
        return w
    card = RolesCard()
    from pathlib import Path
    card.set_roles(Roles({"Claude": "coordenação", "SketchUp / V-Ray": "render"}, "padrão", Path("agent_roles.json")),
                   make_logo=logo, executed={"Claude": "executando · 2 em execução"})
    assert made == ["Claude"]                                                       # no logo known = a text-only row, never a fake mark
    assert card._now["Claude"].text() == "agora: executando · 2 em execução" and not card._now["Claude"].isHidden()
    assert card._now["SketchUp / V-Ray"].isHidden()                                 # nothing measured: nothing shown
    card.set_executed({})
    assert card._now["Claude"].isHidden()
    card.deleteLater()
