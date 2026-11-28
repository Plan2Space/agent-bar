"""Conferir um run com o PDF (pedido do Felipe, 2026-11-28): "isso precisa estar no agent bar, pra gente ter certeza
que o motor tá calculando tudo corretamente de acordo com o PDF da planta".

Somente leitura. Para um run: as vistas 3D / De cima / PDF que EXISTEM (sem arquivo, a opção fica indisponível com o
motivo); as cotas e aberturas medidas no SketchUp reaberto contra o PDF (validation_report: esperado, medido, desvio,
PASS/FAIL); e "Para conferir", na ordem do coordenador: paredes de drywall (inputs/plan.json > decision_registry),
checks que falharam, avisos do functional_report e a contagem do decision_registry. Nada é inventado.
"""
from __future__ import annotations

import json
from pathlib import Path

from agent_bar.cockpit import run_check as RC

RUN = "20261123-planta_74_suite_01-rc6b"


def _w(p: Path, data) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        p.write_text(json.dumps(data), encoding="utf-8")
    else:
        p.write_bytes(data)
    return p


def _engine_run(root: Path) -> Path:
    run = root / "sketchup-mcp-next" / "artifacts" / "planta_74_suite_01" / RUN
    _w(run / "planta_74_suite_01.skp", b"skp")
    _w(run / "preview.png", b"png")
    _w(run / "validation_report.json", {
        "run_id": RUN, "verdict": "FAIL", "failed": ["opening.door_o002.width"],
        "tolerance_policy": {"linear_m": 0.001},
        "checks": [
            {"id": "reopened", "target": "geometry.reopened", "expected": True, "measured": True, "pass": True},
            {"id": "wall.w00.thickness", "target": "walls[w00]", "expected": 0.15, "measured": 0.1504,
             "tolerance": 0.001, "pass": True},
            {"id": "opening.door_o002.width", "target": "openings[o002]", "expected": 0.8, "measured": 0.78,
             "tolerance": 0.001, "pass": False},
            {"id": "walls.footprint_area", "target": "walls", "expected": 1.2, "measured": 1.2, "tolerance": 0.001,
             "pass": True}]})
    _w(run / "functional_report.json", {"verdict": "PASS", "warnings": ["cortina encosta no shaft"], "checks": []})
    _w(run / "decision_registry.json", {
        "counts": {"PDF_MEASURED": 18, "LEGACY_VERIFIED": 24, "HUMAN_APPROVED": 3, "COORDINATOR_ASSUMPTION": 242,
                   "DERIVED": 11, "UNKNOWN": 0},
        "entries": [{"file": "plans/x.json", "pointer": "/walls/3/origin",
                     "origin": "pdf:planta_74.pdf@81722670c028 walls w030 (DRYWALL)", "state": "PDF_MEASURED"},
                    {"file": "plans/x.json", "pointer": "/walls/7/origin",
                     "origin": "pdf:planta_74.pdf@81722670c028 walls w031 (DRYWALL)", "state": "PDF_MEASURED"},
                    {"file": "plans/x.json", "pointer": "/walls/1/origin", "origin": "pdf:planta_74.pdf walls w01",
                     "state": "PDF_MEASURED"}]})
    return run


def _evidence_run(root: Path) -> Path:
    run = root / "evidence" / "planta_74" / "suite_01" / "RC6" / RUN
    _w(run / "planta_74_suite_01.skp", b"skp")
    _w(run / "views" / "top.png", b"png")
    _w(run / "views" / "pdf_x_skp.png", b"png")
    _w(run / "MANIFEST.json", {"run_id": RUN})
    return run


def test_the_views_come_from_any_copy_of_the_same_run_and_missing_ones_say_why(tmp_path):
    engine, evidence = _engine_run(tmp_path), _evidence_run(tmp_path)
    check = RC.load(engine / "planta_74_suite_01.skp", [tmp_path])
    assert check.views["3d"].path == engine / "preview.png"
    assert check.views["top"].path == evidence / "views" / "top.png"
    assert check.views["pdf"].path == evidence / "views" / "pdf_x_skp.png"
    alone = tmp_path / "solo" / "20261122-planta_74_suite_01-exp01" / "planta_74_suite_01.skp"
    _w(alone, b"skp")
    lonely = RC.load(alone, [tmp_path / "solo"])
    assert lonely.views["top"].path is None and "top.png" in lonely.views["top"].why
    assert lonely.views["pdf"].path is None and "pdf_x_skp.png" in lonely.views["pdf"].why


def test_the_measured_rows_compare_pdf_and_sketchup_with_deviation_and_verdict(tmp_path):
    _engine_run(tmp_path)
    ev = _evidence_run(tmp_path)
    check = RC.load(ev / "planta_74_suite_01.skp", [tmp_path])                 # o relatório vem do run do motor
    assert check.verdict == "FAIL" and check.report_source.name == "validation_report.json"
    rows = {r.id: r for r in check.measured}
    assert set(rows) == {"wall.w00.thickness", "opening.door_o002.width", "walls.footprint_area"}  # só cotas e aberturas
    door = rows["opening.door_o002.width"]
    assert (door.expected, door.measured, door.ok) == ("0.8", "0.78", False) and door.deviation == "0.02"
    assert rows["wall.w00.thickness"].deviation == "0.0004" and rows["wall.w00.thickness"].ok


def test_to_check_follows_the_coordinators_order_and_invents_nothing(tmp_path):
    _engine_run(tmp_path)
    ev = _evidence_run(tmp_path)
    check = RC.load(ev / "planta_74_suite_01.skp", [tmp_path])
    kinds = [k for k, _t in check.to_check]
    assert kinds == ["drywall", "drywall", "falhou", "aviso", "registro"]
    texts = [t for _k, t in check.to_check]
    assert "w030" in texts[0] and "w031" in texts[1] and "decision_registry" in texts[0]
    assert "opening.door_o002.width" in texts[2] and "shaft" in texts[3]
    assert "242 valores assumidos, não medidos no PDF" in texts[4]


def test_drywall_prefers_the_runs_own_plan_input(tmp_path):
    engine = _engine_run(tmp_path)
    _w(engine / "inputs" / "plan.json", {"walls": [{"id": "w099", "origin": "pdf:x (DRYWALL)"},
                                                   {"id": "w001", "origin": "pdf:x"}]})
    check = RC.load(engine / "planta_74_suite_01.skp", [tmp_path])
    dry = [t for k, t in check.to_check if k == "drywall"]
    assert len(dry) == 1 and "w099" in dry[0] and "inputs/plan.json" in dry[0]


def test_a_run_without_reports_says_so(tmp_path):
    alone = tmp_path / "solo" / "20261122-planta_74_suite_01-exp01" / "planta_74_suite_01.skp"
    _w(alone, b"skp")
    check = RC.load(alone, [tmp_path / "solo"])
    assert check.measured == [] and check.verdict == "" and "validation_report.json" in check.report_why
    assert ("drywall", "paredes de drywall: não disponível (sem inputs/plan.json nem decision_registry no run)") \
        in check.to_check


def test_loading_writes_nothing(tmp_path):
    _engine_run(tmp_path)
    _evidence_run(tmp_path)
    before = sorted((str(p), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())
    RC.load(tmp_path / "evidence" / "planta_74" / "suite_01" / "RC6" / RUN / "planta_74_suite_01.skp", [tmp_path])
    assert sorted((str(p), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()) == before



def test_readable_names_and_where_each_expected_value_came_from(tmp_path):
    """Revisão do coordenador: o esperado é o valor do PLANO (do PDF ou assumido); a origem vem do decision_registry,
    e o motor numera as paredes do plano como w{k:02d} (walls[k])."""
    engine = _engine_run(tmp_path)
    reg = json.loads((engine / "decision_registry.json").read_text(encoding="utf-8"))
    reg["entries"] = [{"file": "tests/fixtures/plans/x.json", "pointer": "/walls/0/origin",
                       "origin": "pdf:planta_74.pdf walls w004 (ALVENARIA)", "state": "PDF_MEASURED"},
                      {"file": "tests/fixtures/plans/x.json", "pointer": "/openings/0/origin",
                       "origin": "pdf:planta_74.pdf opening o002 (door_arc); width wall to wall; height/sill human",
                       "state": "PDF_MEASURED"}]
    (engine / "decision_registry.json").write_text(json.dumps(reg), encoding="utf-8")
    rows = {r.id: r for r in RC.load(engine / "planta_74_suite_01.skp", [tmp_path]).measured}
    assert (rows["wall.w00.thickness"].name, rows["wall.w00.thickness"].origin) == ("Parede w00 · espessura", "do PDF")
    assert (rows["opening.door_o002.width"].name, rows["opening.door_o002.width"].origin) == ("Porta · largura",
                                                                                            "do PDF")
    assert rows["walls.footprint_area"].name == ""                                  # técnico: fica nos detalhes
    assert RC.human_name("opening.window_o005.sill") == "Janela · peitoril"
    names = RC.opening_names(["opening.door_o010.width", "opening.door_o002.width", "opening.window_o005.width"])
    assert names == {"o002": "Porta 1", "o010": "Porta 2", "o005": "Janela"}       # nunca o id cru
    assert RC.human_name("opening.door_o010.sill", names) == "Porta 2 · peitoril"
    assert RC.human_name("floor.planta_74_suite_01.area") == "Área do piso"
    assert RC.human_name("opening.door_o002.span0") == "" and RC.human_name("floors.count") == ""


def test_views_follow_the_engines_order_run_manifest_then_views_manifest_then_old_folder(tmp_path):
    """sketchup-mcp-next#83: o build novo grava top.png/pdf_x_skp.png na raiz e lista em run_manifest.views; run antigo
    imutável ganha views_manifest.json; a evidência antiga tem views/*.png. Busca nessa ordem."""
    new = tmp_path / "new" / RUN
    _w(new / "planta_74_suite_01.skp", b"skp")
    _w(new / "top.png", b"png")
    _w(new / "pdf_x_skp.png", b"png")
    _w(new / "views" / "top.png", b"old")                                     # existe, mas o manifest vem primeiro
    _w(new / "run_manifest.json", {"views": {"top": "top.png", "pdf_x_skp": "pdf_x_skp.png"}})
    c = RC.load(new / "planta_74_suite_01.skp", [tmp_path / "new"])
    assert c.views["top"].path == new / "top.png" and c.views["pdf"].path == new / "pdf_x_skp.png"

    old = tmp_path / "old" / RUN
    _w(old / "planta_74_suite_01.skp", b"skp")
    _w(old / "run_manifest.json", {"views": None})
    _w(old / "top.png", b"png")
    _w(old / "views_manifest.json", {"schema": "p2s.views_manifest.v1",
                                     "views": [{"path": "top.png", "sha256": "x"}, {"path": "pdf_x_skp.png"}]})
    c = RC.load(old / "planta_74_suite_01.skp", [tmp_path / "old"])
    assert c.views["top"].path == old / "top.png"
    assert c.views["pdf"].path is None and "pdf_x_skp.png" in c.views["pdf"].why     # listado, mas o arquivo não está

    ev = _evidence_run(tmp_path / "ev")
    c = RC.load(ev / "planta_74_suite_01.skp", [tmp_path / "ev"])
    assert c.views["top"].path == ev / "views" / "top.png" and c.views["pdf"].path == ev / "views" / "pdf_x_skp.png"


def test_a_skipped_pdf_sheet_says_the_engines_reason(tmp_path):
    run = tmp_path / RUN
    _w(run / "planta_74_suite_01.skp", b"skp")
    _w(run / "top.png", b"png")
    _w(run / "run_manifest.json", {"views": {"top": "top.png", "pdf_x_skp_skipped": "plano sem PDF de origem"}})
    c = RC.load(run / "planta_74_suite_01.skp", [tmp_path])
    assert c.views["pdf"].path is None and "plano sem PDF de origem" in c.views["pdf"].why


def test_height_and_sill_get_their_origin_when_the_registry_points_to_them(tmp_path):
    """SHOULD do revisor no #240: altura e peitoril também mostram a origem, quando o decision_registry tem ponteiro
    para eles (/openings/k/height|sill/origin). Sem ponteiro, "—" (não se supõe que vieram do PDF)."""
    engine = _engine_run(tmp_path)
    v = json.loads((engine / "validation_report.json").read_text(encoding="utf-8"))
    v["checks"] += [{"id": "opening.door_o002.top", "expected": 2.1, "measured": 2.1, "tolerance": 0.001, "pass": True},
                    {"id": "opening.door_o002.sill", "expected": 0.0, "measured": 0.0, "tolerance": 0.001,
                     "pass": True}]
    (engine / "validation_report.json").write_text(json.dumps(v), encoding="utf-8")
    reg = json.loads((engine / "decision_registry.json").read_text(encoding="utf-8"))
    plan = "tests/fixtures/plans/x.json"
    reg["entries"] = [{"file": plan, "pointer": "/openings/0/origin", "state": "PDF_MEASURED",
                       "origin": "pdf:planta_74.pdf opening o002 (door_arc); width wall to wall; height/sill human"},
                      {"file": plan, "pointer": "/openings/0/height/origin", "state": "HUMAN_APPROVED",
                       "origin": "human:Felipe/2026-11-22"}]
    (engine / "decision_registry.json").write_text(json.dumps(reg), encoding="utf-8")
    rows = {r.id: r for r in RC.load(engine / "planta_74_suite_01.skp", [tmp_path]).measured}
    assert rows["opening.door_o002.width"].origin == "do PDF"
    assert rows["opening.door_o002.top"].origin == "aprovado pelo Felipe"           # tem ponteiro próprio
    assert rows["opening.door_o002.sill"].origin == ""                              # sem ponteiro: não se supõe
