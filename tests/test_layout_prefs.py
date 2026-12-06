"""MC-06a: modes and personalization are pure data; the bar shows exactly what the prefs say and never writes real settings."""
from agent_bar import layout_prefs as lp
from agent_bar import settings as cfg


def test_mode_defaults_and_unknown_mode_falls_back_to_normal():
    s = cfg.Settings()
    assert lp.effective(s).mode == "normal" and lp.effective(s).show["done"] is False
    s.bar_mode = "compact"
    assert lp.effective(s).show["resources"] is False and lp.effective(s).show["sessions"] is True
    s.bar_mode = "full"
    assert all(lp.effective(s).show.values())
    s.bar_mode = "bogus"
    assert lp.effective(s).mode == "normal"


def test_toggling_one_item_starts_from_the_current_mode_and_becomes_custom():
    s = cfg.Settings(bar_mode="compact")
    lp.toggle_show(s, "resources", True)
    p = lp.effective(s)
    assert p.mode == "custom" and p.show["resources"] is True and p.show["prs"] is False and p.show["sessions"] is True
    lp.toggle_show(s, "nope", True)                                           # chave inválida: nada muda
    assert lp.effective(s).show == p.show


def test_icon_size_and_clamp_and_settings_roundtrip(tmp_path):
    s = cfg.Settings(icon_px=500, auto_collapse_s=-5, bar_mode="zzz", opacity=9)
    cfg.save(s, tmp_path / "s.json")
    got = cfg.load(tmp_path / "s.json")
    assert got.icon_px == 48 and got.auto_collapse_s == 0 and got.bar_mode == "normal" and got.opacity == 1.0
    assert lp.effective(cfg.Settings(icon_px=0)).icon_px == lp.ICON_DEFAULT and lp.effective(cfg.Settings(icon_px=3)).icon_px == lp.ICON_MIN
