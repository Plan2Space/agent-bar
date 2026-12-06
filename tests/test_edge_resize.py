"""MC-06b: edge geometry is pure and monitor-aware; the bar resizes by its edges, sheds low-priority groups instead of cutting
text, remembers its size per monitor, and the lock/minimize stop resizing."""
from agent_bar import geometry as geo
from agent_bar import settings as cfg

AREA = geo.Rect(-1920, 0, 1920, 1040)                                         # monitor à esquerda, origem negativa


def test_edge_hit_only_on_the_horizontal_borders():
    assert geo.edge_hit(0, 640) == "left" and geo.edge_hit(5, 640) == "left"
    assert geo.edge_hit(634, 640) == "right" and geo.edge_hit(639, 640) == "right"
    assert geo.edge_hit(300, 640) is None and geo.edge_hit(3, 10) is None


def test_resize_right_edge_keeps_left_and_respects_limits():
    assert geo.resize_horizontal(-1000, 640, "right", 100, AREA) == (-1000, 740)
    assert geo.resize_horizontal(-1000, 640, "right", -900, AREA) == (-1000, geo.MIN_BAR_W)
    left, w = geo.resize_horizontal(-1000, 640, "right", 5000, AREA)
    assert left == -1000 and left + w == AREA.right - geo.MARGIN                # nunca passa do monitor


def test_resize_left_edge_keeps_right_and_respects_limits():
    assert geo.resize_horizontal(-1000, 640, "left", -100, AREA) == (-1100, 740)
    lf, w = geo.resize_horizontal(-1000, 640, "left", 900, AREA)
    assert lf + w == -360 and w == geo.MIN_BAR_W
    lf, w = geo.resize_horizontal(-1800, 640, "left", -5000, AREA)
    assert lf == AREA.left + geo.MARGIN and lf + w == -1160


def test_screen_layouts_in_settings_are_sanitised(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"bar_w": 50, "screen_layouts": {"A@1x1": {"x": 1, "y": 2, "w": 700}, "bad": 3, "worse": {"x": "a"}}}',
                 encoding="utf-8")
    got = cfg.load(p)
    assert got.bar_w == 320 and got.screen_layouts == {"A@1x1": {"x": 1, "y": 2, "w": 700}}
