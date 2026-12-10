"""M3 / S00-13: execucoes do motor lidas de `runs/<run_id>/` (S00-02 C3 manifest, C4 geometry_report, C5 validation_report).

Os manifests daqui sao FIXTURES DE TESTE (run_id `test-*`), escritos em tmp_path. Nao sao resultado do motor.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from agent_bar import runs as rn

HEAD = "0123456789abcdef0123456789abcdef01234567"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32           # cabecalho PNG minimo; o leitor nao decodifica, so confere hash


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_run(root: Path, run_id: str = "test-room_001-a", *, verdict: str = "PASS", visual: str = "PENDING_HUMAN",
             reopened: bool = True, status: str = "OK", tamper: str | None = None, drop: str | None = None,
             started: str = "2026-11-20T10:00:00Z", extra_artifact: dict | None = None) -> Path:
    d = root / run_id
    d.mkdir(parents=True)
    geometry = json.dumps({"schema_version": "1.0.0", "run_id": run_id, "skp_sha256": _sha(b"skp"), "reopened": reopened,
                           "units": "m"}).encode()
    validation = json.dumps({"schema_version": "1.0.0", "run_id": run_id, "verdict": verdict, "visual_verdict": visual,
                             "checks": [{"id": "c1", "target": "opening.door_01.width", "expected": 0.8, "measured": 0.8,
                                         "tolerance": 0.005, "pass": verdict == "PASS"}]}).encode()
    files = {"skp": ("room_001.skp", b"skp"), "preview": ("preview.png", PNG), "geometry_report": ("geometry_report.json", geometry),
             "validation_report": ("validation_report.json", validation), "log": ("build.log", b"build ok\n")}
    artifacts = []
    for role, (name, data) in files.items():
        if role != drop:
            (d / name).write_bytes(data)
        artifacts.append({"role": role, "path": name, "sha256": _sha(data), "bytes": len(data)})
    if extra_artifact:
        artifacts.append(extra_artifact)
    if tamper:
        (d / files[tamper][0]).write_bytes(b"changed after the manifest")
    manifest = {"schema_version": "1.0.0", "run_id": run_id, "started_at": started, "finished_at": started.replace("10:00", "10:02"),
                "engine": {"repo": "Plan2Space/sketchup-mcp-next", "commit": HEAD, "dirty": False},
                "fixture": {"path": "tests/fixtures/rooms/room_001.json", "sha256": _sha(b"fixture")},
                "sketchup": {"version": "26.0.0", "exe_path": "C:/x/SketchUp.exe", "pid": 1},
                "host": {"os": "Windows", "python": "3.12"}, "artifacts": artifacts,
                "steps": [{"name": "build", "status": "OK", "elapsed_s": 3.5}, {"name": "reopen", "status": "OK", "elapsed_s": 1.0}],
                "status": status}
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return d


def test_no_configured_source_says_so_instead_of_showing_an_empty_success():
    v = rn.collect_runs(None)
    assert v.state == "sem_fonte" and v.runs == [] and "AGENT_BAR_RUNS_DIR" in v.reason


def test_a_missing_or_empty_runs_dir_is_sem_dados(tmp_path):
    assert rn.collect_runs(tmp_path / "nope").state == "sem_dados"
    assert not (tmp_path / "nope").exists()                                          # leitura nunca cria a pasta
    assert rn.collect_runs(tmp_path).state == "sem_dados"


def test_a_complete_run_is_tied_to_its_head_and_its_evidence_is_verified(tmp_path):
    make_run(tmp_path)
    v = rn.collect_runs(tmp_path)
    assert v.state == "lido" and len(v.runs) == 1
    r = v.runs[0]
    assert r.run_id == "test-room_001-a" and r.status == "OK" and r.engine_commit == HEAD and r.engine_repo == "Plan2Space/sketchup-mcp-next"
    assert r.verdict == "PASS" and r.visual_verdict == "PENDING_HUMAN" and r.reopened is True
    assert r.problems == [] and all(a.ok for a in r.artifacts)
    assert r.preview_path == tmp_path / "test-room_001-a" / "preview.png"
    assert r.report_paths["validation_report"].name == "validation_report.json" and r.report_paths["manifest"].name == "manifest.json"
    assert [s.name for s in r.steps] == ["build", "reopen"] and r.duration_s == 120


def test_an_artifact_changed_after_the_manifest_is_not_evidence(tmp_path):
    make_run(tmp_path, tamper="preview")
    r = rn.collect_runs(tmp_path).runs[0]
    assert r.preview_path is None and any("preview" in p and "sha256" in p for p in r.problems)


def test_a_missing_artifact_is_reported_as_missing_evidence(tmp_path):
    make_run(tmp_path, drop="validation_report")
    r = rn.collect_runs(tmp_path).runs[0]
    assert r.verdict is None and any("validation_report" in p and "ausente" in p for p in r.problems)


def test_an_agent_filled_visual_verdict_is_flagged_never_shown_as_approved(tmp_path):
    make_run(tmp_path, visual="APPROVED")
    r = rn.collect_runs(tmp_path).runs[0]
    assert r.visual_verdict == "APPROVED" and any("PENDING_HUMAN" in p for p in r.problems)


def test_a_report_without_reopen_invalidates_a_pass(tmp_path):
    make_run(tmp_path, reopened=False)
    r = rn.collect_runs(tmp_path).runs[0]
    assert r.reopened is False and any("reopened" in p for p in r.problems)


def test_a_failed_run_keeps_its_status_and_verdict(tmp_path):
    make_run(tmp_path, verdict="FAIL", status="OK")
    make_run(tmp_path, "test-room_001-b", status="BUILD_FAILED", drop="preview", started="2026-11-20T11:00:00Z")
    runs = rn.collect_runs(tmp_path).runs
    assert [r.run_id for r in runs] == ["test-room_001-b", "test-room_001-a"]                # mais recente primeiro
    assert runs[0].status == "BUILD_FAILED" and runs[1].verdict == "FAIL"


def test_an_artifact_path_outside_the_run_dir_is_refused(tmp_path):
    (tmp_path / "secret.txt").write_text("x")
    make_run(tmp_path, extra_artifact={"role": "log", "path": "../secret.txt", "sha256": _sha(b"x"), "bytes": 1})
    r = rn.collect_runs(tmp_path).runs[0]
    assert any("fora da pasta" in p for p in r.problems)
    assert not [a for a in r.artifacts if a.path == "../secret.txt" and a.ok]


def test_an_unreadable_or_incompatible_manifest_is_listed_with_the_reason(tmp_path):
    (tmp_path / "test-bad").mkdir()
    (tmp_path / "test-bad" / "manifest.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "test-v2").mkdir()
    (tmp_path / "test-v2" / "manifest.json").write_text(json.dumps({"schema_version": "2.0.0", "run_id": "test-v2"}), encoding="utf-8")
    runs = {r.run_id: r for r in rn.collect_runs(tmp_path).runs}
    assert runs["test-bad"].status == "MANIFEST_ILEGIVEL" and runs["test-bad"].problems
    assert runs["test-v2"].status == "MANIFEST_INCOMPATIVEL" and "2.0.0" in runs["test-v2"].problems[0]


def test_a_head_that_is_not_a_full_sha_is_flagged(tmp_path):
    d = make_run(tmp_path)
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    m["engine"]["commit"] = "abc123"
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    r = rn.collect_runs(tmp_path).runs[0]
    assert any("SHA completo" in p for p in r.problems)


def test_reading_runs_never_writes_anything(tmp_path):
    make_run(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    rn.collect_runs(tmp_path)
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before


# ------------------------------------------------------------------------------------------------ UI (Central completa)
from tests.test_agent_bar import gui, snap  # noqa: E402,F401


def _full(bar, s):
    bar.on_snapshot(s)
    bar.toggle_details()
    bar.details.toggle_full_mode()
    return bar.details.operations


def test_full_view_says_no_engine_run_is_shown_without_a_source(gui):  # noqa: F811
    bar, app, tmp = gui
    ops = _full(bar, snap(tmp))
    text = ops.cards["runs"].text()
    assert "SEM FONTE" in text and "AGENT_BAR_RUNS_DIR" in text and ops.preview.pixmap().isNull()
    bench = ops.cards["benchmark"].text()
    assert "SEM FONTE" in bench and "AGENT_BAR_BENCHMARK_DIR" in bench and "ainda nao publicado" not in bench


def test_full_view_shows_run_head_verdict_problems_and_the_preview(gui, tmp_path):  # noqa: F811
    from PySide6.QtGui import QImage

    bar, app, tmp = gui
    root = tmp_path / "runs"
    d = make_run(root)
    img = QImage(64, 40, QImage.Format.Format_RGB32)
    img.fill(0x3366AA)
    img.save(str(d / "preview.png"))
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    for a in m["artifacts"]:
        if a["role"] == "preview":
            a["sha256"] = _sha((d / "preview.png").read_bytes())
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    make_run(root, "test-room_001-b", verdict="FAIL", tamper="preview", started="2026-11-20T09:00:00Z")
    s = snap(tmp)
    s.runs = rn.collect_runs(root)
    ops = _full(bar, s)
    text = ops.cards["runs"].text()
    assert "test-room_001-a" in text and HEAD[:12] in text and "PASS" in text and "PENDING_HUMAN" in text
    assert "test-room_001-b" in text and "FAIL" in text and "sha256 nao confere" in text
    assert 'href="file:' in text                                                          # relatorios e manifest abrem pelo link
    assert not ops.preview.pixmap().isNull() and "test-room_001-a" in ops.preview_caption.text()


# ------------------------------------------------------------------------------------------------ layout real do motor (sketchup-mcp-next 938e6df)
def _as_engine_layout(root: Path, room: str, run_dir: Path, *, plan_override: bool = False, failed: list | None = None) -> Path:
    """Move uma execucao de teste para artifacts/<room>/<run_id>/run_manifest.json, como o motor publica."""
    target = root / room / run_dir.name
    target.parent.mkdir(parents=True, exist_ok=True)
    run_dir.rename(target)
    m = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    m["plan_override"] = plan_override
    (target / "manifest.json").unlink()
    (target / "run_manifest.json").write_text(json.dumps(m), encoding="utf-8")
    if failed is not None:
        v = json.loads((target / "validation_report.json").read_text(encoding="utf-8"))
        v["checks"] = failed
        data = json.dumps(v).encode()
        (target / "validation_report.json").write_bytes(data)
        for a in m["artifacts"]:
            if a["role"] == "validation_report":
                a["sha256"], a["bytes"] = _sha(data), len(data)
        (target / "run_manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return target


def test_engine_layout_with_run_manifest_one_level_below_the_room_is_read(tmp_path):
    staging, root = tmp_path / "staging", tmp_path / "artifacts"
    _as_engine_layout(root, "room_001", make_run(staging, "test-room_001-l2"))
    v = rn.collect_runs(root)
    assert v.state == "lido" and [r.run_id for r in v.runs] == ["test-room_001-l2"]
    r = v.runs[0]
    assert r.problems == [] and r.report_paths["manifest"].name == "run_manifest.json" and r.preview_path is not None


def test_failed_checks_and_plan_override_are_shown(tmp_path):
    staging, root = tmp_path / "staging", tmp_path / "artifacts"
    bad = [{"id": "opening.door_01.width", "target": "opening.door_01.width", "expected": 0.8, "measured": 0.82, "tolerance": 0.001, "pass": False},
           {"id": "floor.area", "target": "floor.area", "expected": 12.0, "measured": 12.0, "tolerance": 0.01, "pass": True}]
    _as_engine_layout(root, "room_001", make_run(staging, "test-room_001-planner_error", verdict="FAIL"), plan_override=True, failed=bad)
    r = rn.collect_runs(root).runs[0]
    assert r.verdict == "FAIL" and r.plan_override is True
    assert r.failed_checks == ["opening.door_01.width: esperado 0.8, medido 0.82 (tol 0.001)"]


def test_full_view_lists_failed_checks_and_the_forced_plan(gui, tmp_path):  # noqa: F811
    bar, app, tmp = gui
    staging, root = tmp_path / "staging", tmp_path / "artifacts"
    bad = [{"id": "opening.door_01.width", "target": "opening.door_01.width", "expected": 0.8, "measured": 0.82, "tolerance": 0.001, "pass": False}]
    _as_engine_layout(root, "room_001", make_run(staging, "test-room_001-planner_error", verdict="FAIL"), plan_override=True, failed=bad)
    s = snap(tmp)
    s.runs = rn.collect_runs(root)
    text = _full(bar, s).cards["runs"].text()
    assert "checks reprovados: opening.door_01.width" in text and "plan_override" in text


def test_run_in_progress_is_not_cut_by_the_limit_even_with_many_manifest_runs(tmp_path):
    from agent_bar.runs import collect_runs
    for i in range(12):
        make_run(tmp_path, f"done-{i:02d}", started=f"2026-11-20T10:{i:02d}:00Z")
    live = tmp_path / "live"
    live.mkdir()
    (live / "spans.jsonl").write_text(json.dumps({"schema": "p2s_span/1.0", "event": "span_started", "span_id": "s1", "name": "run",
                                                  "start_ts": "2026-11-01T00:00:00Z"}) + "\n", encoding="utf-8")
    view = collect_runs(tmp_path)
    assert len(view.runs) == 10 and view.runs[0].status == "EM_ANDAMENTO" and view.runs[0].run_id == "live"


def test_spans_next_to_an_invalid_manifest_do_not_mask_the_broken_manifest(tmp_path):
    from agent_bar.runs import collect_runs
    d = tmp_path / "r"
    d.mkdir()
    (d / "spans.jsonl").write_text("", encoding="utf-8")
    (d / "manifest.json").write_text("{not json", encoding="utf-8")
    assert collect_runs(tmp_path).runs[0].status == "MANIFEST_ILEGIVEL"


# ------------------------------------------------------------------------------- varias raizes (AGENT_BAR_RUNS_DIR com ';')
def test_the_env_value_may_list_several_roots_separated_by_semicolons(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_BAR_RUNS_DIR", f" {tmp_path / 'a'} ;; {tmp_path / 'b'} ; ")
    assert rn.runs_dirs_from_env() == [tmp_path / "a", tmp_path / "b"]
    monkeypatch.setenv("AGENT_BAR_RUNS_DIR", "  ")
    assert rn.runs_dirs_from_env() == []
    monkeypatch.delenv("AGENT_BAR_RUNS_DIR")
    assert rn.runs_dirs_from_env() == []


def test_a_running_render_in_a_second_root_appears_and_pushes_nothing_out_of_the_first(tmp_path):
    evidence, engine = tmp_path / "evidence", tmp_path / "engine" / "runs"
    for i in range(12):
        make_run(evidence, f"done-{i:02d}", started=f"2026-11-20T10:{i:02d}:00Z")
    before = [r.run_id for r in rn.collect_runs(evidence).runs]
    live = engine / "20261209-live"                                                  # layout padrao do motor: runs/<run_id>/
    live.mkdir(parents=True)
    (live / "spans.jsonl").write_text("", encoding="utf-8")
    view = rn.collect_runs([evidence, engine])
    ids = [r.run_id for r in view.runs]
    assert len(before) == 10 and ids[0] == "20261209-live" and set(before) <= set(ids) and len(ids) == 11
    assert str(evidence) in view.reason and str(engine) in view.reason and view.reason.startswith("13 ")


def test_a_missing_root_is_said_and_does_not_hide_the_others(tmp_path):
    make_run(tmp_path / "ok", "done-01")
    view = rn.collect_runs([tmp_path / "gone", tmp_path / "ok"])
    assert view.state == "lido" and [r.run_id for r in view.runs] == ["done-01"]
    assert "nao existe" in view.reason and str(tmp_path / "gone") in view.reason
    assert not (tmp_path / "gone").exists()                                          # leitura nunca cria a pasta


def test_overlapping_roots_do_not_show_the_same_run_twice(tmp_path):
    make_run(tmp_path / "runs" / "room", "done-01")
    view = rn.collect_runs([tmp_path / "runs", tmp_path / "runs" / "room", tmp_path / "runs"])
    assert [r.run_id for r in view.runs] == ["done-01"]


def test_no_root_at_all_is_sem_fonte_and_only_missing_roots_are_sem_dados(tmp_path):
    assert rn.collect_runs([]).state == "sem_fonte"
    view = rn.collect_runs([tmp_path / "x", tmp_path / "y"])
    assert view.state == "sem_dados" and str(tmp_path / "x") in view.reason and str(tmp_path / "y") in view.reason


def _spans_only(root: Path, run_id: str, *, started: str, age_s: float = 0.0) -> Path:
    """Execucao sem manifesto: so um span aberto; `age_s` envelhece o arquivo."""
    d = root / run_id
    d.mkdir(parents=True)
    f = d / "spans.jsonl"
    f.write_text(json.dumps({"schema": "p2s_span/1.0", "event": "span_started", "span_id": "s1", "stage": "run", "name": "render",
                             "start_ts": started}) + "\n", encoding="utf-8")
    t = f.stat().st_mtime - age_s
    os.utime(f, (t, t))
    return d


def test_an_interrupted_run_does_not_stay_on_top_of_newer_finished_ones(tmp_path):
    _spans_only(tmp_path, "interrupted", started="2026-11-19T10:00:00Z", age_s=3600)
    make_run(tmp_path, "newer-done", started="2026-11-20T10:00:00Z")
    assert [r.run_id for r in rn.collect_runs(tmp_path).runs] == ["newer-done", "interrupted"]


def test_a_run_still_writing_comes_first_across_folders(tmp_path):
    make_run(tmp_path / "a", "done", started="2026-11-30T10:00:00Z")
    _spans_only(tmp_path / "b", "writing", started="2026-11-01T10:00:00Z")
    assert [r.run_id for r in rn.collect_runs([tmp_path / "a", tmp_path / "b"]).runs] == ["writing", "done"]


def test_only_the_runs_that_will_be_listed_are_read_and_hashed(tmp_path, monkeypatch):
    for i in range(15):
        make_run(tmp_path, f"done-{i:02d}", started=f"2026-11-20T10:{i:02d}:00Z")
    read = []
    real = rn.read_run
    monkeypatch.setattr(rn, "read_run", lambda d, **kw: read.append(d.name) or real(d, **kw))
    view = rn.collect_runs(tmp_path)
    assert len(read) == 10 and sorted(read) == [f"done-{i:02d}" for i in range(5, 15)]
    assert view.reason.startswith("15 ")


def test_a_run_cut_by_one_root_limit_still_appears_through_an_overlapping_root(tmp_path):
    make_run(tmp_path / "all", "newer", started="2026-11-20T11:00:00Z")
    make_run(tmp_path / "all" / "room", "older", started="2026-11-20T10:00:00Z")
    view = rn.collect_runs([tmp_path / "all", tmp_path / "all" / "room"], limit=1)
    assert [r.run_id for r in view.runs] == ["newer", "older"] and view.reason.startswith("2 ")


def test_an_empty_root_is_named_next_to_a_missing_one(tmp_path):
    (tmp_path / "empty").mkdir()
    view = rn.collect_runs([tmp_path / "empty", tmp_path / "gone"])
    assert view.state == "sem_dados" and str(tmp_path / "empty") in view.reason and str(tmp_path / "gone") in view.reason


def test_the_card_keeps_showing_the_runs_of_a_folder_when_another_has_only_newer_ones(gui, tmp_path):  # noqa: F811
    bar, app, tmp = gui
    for i in range(7):
        make_run(tmp_path / "evidence", f"evid-{i}", started=f"2026-11-20T10:{i:02d}:00Z")
        make_run(tmp_path / "engine", f"engine-{i}", started=f"2026-12-01T10:{i:02d}:00Z")
    s = snap(tmp)
    s.runs = rn.collect_runs([tmp_path / "evidence", tmp_path / "engine"])
    text = _full(bar, s).cards["runs"].text()
    for prefix in ("evid", "engine"):
        assert all(f"<b>{prefix}-{i}</b>" in text for i in range(1, 7)) and f"<b>{prefix}-0</b>" not in text   # 6 por pasta
