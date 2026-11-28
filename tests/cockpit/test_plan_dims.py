"""Planta com cotas internas (pedido do Felipe, 2026-11-28): "uma linha de parede a parede com a medida em metros e
centímetros, para o usuário saber se um móvel cabe". Geometria pura (sem Qt), lida do geometry_report e do layout."""
from __future__ import annotations

import json

import pytest

from agent_bar.cockpit import plan_dims as D

# um L conhecido (m): 4 de largura, 3 de profundidade, com um dente de 0,20 m (curto demais para cota)
L_SHAPE = [(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (1.2, 1.0), (1.2, 1.2), (1.0, 1.2), (1.0, 3.0), (0.0, 3.0)]


def test_the_label_says_meters_and_centimeters():
    assert D.label(2.45) == "2,45 m (245 cm)" and D.label(0.709) == "0,71 m (71 cm)"     # vírgula (pt-BR)


def test_every_edge_of_at_least_25_cm_gets_a_dimension_and_short_ones_do_not():
    dims = D.edge_dims(L_SHAPE)
    got = sorted(round(d.length, 2) for d in dims)
    assert got == [1.0, 1.0, 1.8, 2.8, 3.0, 4.0]                              # os dois lados de 0,20 m ficam sem cota
    assert all(d.text == D.label(d.length) for d in dims)


def test_dimension_lines_sit_inside_the_room():
    for d in D.edge_dims(L_SHAPE):
        mx, my = (d.a[0] + d.b[0]) / 2, (d.a[1] + d.b[1]) / 2
        assert D.inside(L_SHAPE, (mx, my)), d                                 # a linha de cota fica do lado de dentro


def test_overall_width_and_depth():
    w, h = D.overall(L_SHAPE)
    assert (round(w.length, 2), round(h.length, 2)) == (4.0, 3.0)
    assert w.text.startswith("Largura total interna 4,00 m (400 cm)") and "Profundidade" in h.text


def test_labels_are_spread_until_none_overlaps():
    boxes = [D.Box(0, 0, 50, 12, (0, 1)), D.Box(10, 2, 50, 12, (0, 1)), D.Box(20, 4, 50, 12, (0, 1)),
             D.Box(200, 0, 40, 12, (1, 0))]
    placed = D.spread(boxes)
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            assert not a.intersects(b), (a, b)
    assert placed[3] == boxes[3]                                               # quem não colide não se mexe


def test_the_plan_is_read_from_the_runs_own_reports_and_says_why_when_missing(tmp_path):
    run = tmp_path / "20261123-planta_74_suite_01-rc7b"
    run.mkdir()
    plan, why = D.load_plan([run])
    assert plan is None and "geometry_report.json" in why
    (run / "geometry_report.json").write_text(json.dumps({
        "floors": [{"polygon": [list(p) for p in L_SHAPE], "area": 6.92}],
        "openings": [{"id": "o00", "kind": "door", "axis": "y", "span": [1.5, 2.3], "cross": [-0.1, 0.0], "width": 0.8},
                     {"id": "o01", "kind": "window", "axis": "x", "span": [1.5, 3.1], "cross": [-0.1, 0.0], "width": 1.6}]}),
        encoding="utf-8")
    (run / "layout.json").write_text(json.dumps({"items": {
        "bed": {"class": "bed", "rect": [0.1, 1.5, 1.3, 2.9]}, "rug": {"class": "rug", "rect": [0, 1, 0, 1]},
        "decor_vaso": {"class": "decor", "rect": [0, 0.1, 0, 0.1]}}}), encoding="utf-8")
    plan, why = D.load_plan([run])
    assert why == "" and plan.area == pytest.approx(6.92) and len(plan.openings) == 2
    assert [(f.name, round(f.w, 2), round(f.h, 2)) for f in plan.furniture] == [("Cama", 1.4, 1.6)]
    assert plan.openings[0].text == "Porta · 0,80 m (80 cm)" and plan.openings[1].text == "Janela · 1,60 m (160 cm)"
    assert all("o0" not in o.text for o in plan.openings)                     # o id cru nunca aparece
    assert plan.furniture[0].text == "Cama 1,40 × 1,60 m · 2,24 m²"
    assert plan.source == run / "geometry_report.json"


def test_openings_get_names_from_the_plan_by_kind_and_width_and_never_the_raw_id():
    """O run não guarda "porta de entrada"/"porta do banho": as portas são numeradas pela ordem do id do plano, e cada
    abertura medida recebe o nome da abertura do plano de mesmo tipo e largura (±1 mm). Caso real da Suíte 01: o00
    mede 0,811 m (= door_o010) e o02 mede 0,709 m (= door_o002)."""
    measured = [D.Opening("o00", "door", (0, 1.8), (0, 2.6), 0.81125), D.Opening("o01", "window", (1.7, 0), (3.4, 0), 1.60683),
                D.Opening("o02", "door", (4.1, 2.5), (4.9, 2.5), 0.70946)]
    names = {"o002": "Porta 1", "o010": "Porta 2", "o005": "Janela"}
    widths = {"o002": ("door", 0.709461), "o010": ("door", 0.811253), "o005": ("window", 1.606826)}
    D.number_openings(measured, names, widths)
    assert [o.name for o in measured] == ["Porta 2", "Janela", "Porta 1"]
    fallback = [D.Opening("a", "door", (0, 0), (0, 1), 0.8), D.Opening("b", "door", (0, 0), (0, 1), 0.7)]
    D.number_openings(fallback)
    assert [o.name for o in fallback] == ["Porta 1", "Porta 2"]                   # sem plano: na ordem medida
