"""Execução de render do motor (C13): render_manifest.json + render_report.json, e "em andamento" só com prova.

Dados sintéticos: nomes e valores inventados aqui, nenhum arquivo copiado do motor."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

import pytest

from agent_bar import approvals
from agent_bar import runs as rn
from agent_bar import trace_view as tv
from agent_bar.collectors import Proc
from tests.test_agent_bar import gui, snap  # noqa: F401

HEAD = "a" * 40
PNG = b"png-bytes"
SHA = hashlib.sha256(PNG).hexdigest()
NOW = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)      # relógio dos testes: nada depende do relógio real


def make_render(root: Path, run_id: str = "render-1", *, verdict: str = "PASS", status: str = "OK", visual: str = "PENDING_HUMAN",
                report: bool = True, report_run_id: str | None = None, png: bytes = PNG, error: str | None = None) -> Path:
    d = root / run_id
    (d / "renders").mkdir(parents=True)
    (d / "renders" / "cena_frente.png").write_bytes(png)
    (d / "renders" / "cena_frente.vray.log").write_text("Closing log - 0 error(s)", encoding="utf-8")
    manifest = {
        "schema_version": "1.0.0", "run_id": run_id, "render_id": "demo", "started_at": "2026-12-01T10:00:00Z",
        "finished_at": "2026-12-01T10:09:00Z", "engine": {"repo": approvals.ENGINE_REPO, "commit": HEAD, "dirty": False},
        "render_spec": {"path": "tests/fixtures/render/demo.render.json", "sha256": "0" * 64},
        "export": {"elapsed_s": 60.5}, "status": status, "verdict": verdict, "error": error,
        "outputs": [{"key": "cena_frente", "png": "renders/cena_frente.png", "png_sha256": SHA,
                     "log": "renders/cena_frente.vray.log"}],
    }
    (d / "render_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if report:
        (d / "render_report.json").write_text(json.dumps({
            "schema_version": "1.0.0", "report_kind": "render", "run_id": report_run_id or run_id, "verdict": verdict,
            "blocked_reason": None, "visual_verdict": visual,
            "checks": [{"id": "cena.frente.size", "expected": [10, 10], "measured": [10, 10], "pass": verdict == "PASS"}],
            "images": {"cena.frente": {"png": "cena_frente.png", "sha256": SHA, "frame_s": 504.9}},
        }), encoding="utf-8")
    return d


def make_open_render(root: Path, run_id: str = "live", *, age_s: float = 0.0, closed: bool = False) -> Path:
    """Execução sem manifesto: export concluído e um frame aberto (ou fechado), com o arquivo envelhecido em `age_s`."""
    d = root / run_id
    d.mkdir(parents=True)
    start = NOW - dt.timedelta(seconds=age_s + 5)
    ts = start.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    base = {"schema": "p2s_span/1.0", "span_id": "f1", "stage": "render", "name": "cena_frente", "camera": "frente",
            "vray_mode": "cpu", "unit_total": 1, "start_ts": ts}
    lines = [{**base, "event": "span_started"}]
    if closed:
        lines.append({**base, "event": "span_finished", "end_ts": ts, "outcome": "ok"})
    f = d / "spans.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    t = NOW.timestamp() - age_s
    os.utime(f, (t, t))
    return d


def vray_on(d: Path, name: str = "vray.exe") -> Proc:
    return Proc(4321, 1, name, f'"C:\\x\\{name}" -sceneFile={d.resolve()}\\scenes\\cena_frente.vrscene -display=0')


def test_a_finished_render_is_read_as_finished_with_verdict_and_time_per_image(tmp_path):
    d = make_render(tmp_path)
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert (r.kind, r.status, r.verdict, r.visual_verdict) == ("render", "OK", "PASS", "PENDING_HUMAN")
    assert r.problems == [] and r.engine_commit == HEAD and r.duration_s == 540
    assert r.image_times == [("cena.frente", 504.9)] and [s.name for s in r.steps] == ["export"]
    assert r.preview_path == (d / "renders" / "cena_frente.png").resolve()
    assert {"manifest", "render_report", "log"} <= set(r.report_paths)


def test_a_render_png_that_does_not_match_the_manifest_is_not_evidence(tmp_path):
    make_render(tmp_path, png=b"outro")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert any("sha256 nao confere" in p for p in r.problems) and r.preview_path is None


def test_a_render_without_report_has_no_verdict_and_says_so(tmp_path):
    make_render(tmp_path, report=False)
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert r.verdict is None and any("render_report.json" in p for p in r.problems)


def test_a_report_of_another_run_is_refused(tmp_path):
    make_render(tmp_path, report_run_id="outra")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert r.verdict is None and any("outra execução" in p for p in r.problems)


def test_a_machine_visual_verdict_is_flagged(tmp_path):
    make_render(tmp_path, visual="APPROVED")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert any("so o humano decide" in p for p in r.problems)


def test_a_blocked_render_shows_the_engine_error_and_the_failed_check(tmp_path):
    make_render(tmp_path, verdict="BLOCKED", status="BLOCKED", error="PATH_NOT_ALLOWED")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert r.status == "BLOCKED" and r.verdict == "BLOCKED" and any("PATH_NOT_ALLOWED" in p for p in r.problems)
    assert r.failed_checks == ["cena.frente.size: esperado [10, 10], medido [10, 10]"]


def test_an_open_span_with_a_recent_file_is_in_progress(tmp_path):
    make_open_render(tmp_path)
    (r,) = rn.collect_runs(tmp_path, procs=[], now=NOW.timestamp()).runs
    assert r.status == "EM_ANDAMENTO" and r.problems == [] and "spans gravados há" in r.note


def test_an_open_span_with_an_old_file_and_no_engine_process_is_not_in_progress(tmp_path):
    make_open_render(tmp_path, age_s=600)
    (r,) = rn.collect_runs(tmp_path, procs=[], now=NOW.timestamp()).runs
    assert r.status == "SEM_MANIFESTO" and any("interrompida ou sem confirmação" in p for p in r.problems)
    assert tv.render_progress([r], NOW) is None


def test_a_long_vray_frame_stays_in_progress_while_its_process_is_alive(tmp_path):
    d = make_open_render(tmp_path, age_s=600)
    view = rn.collect_runs(tmp_path, procs=[vray_on(d)], now=NOW.timestamp())
    (r,) = view.runs
    now = NOW
    assert r.status == "EM_ANDAMENTO" and "PID 4321" in r.note
    assert tv.render_progress(view, now) == "Render 0/1" and tv.live_vray_mode(view, now) == "cpu"


def test_a_process_of_another_run_or_of_another_program_does_not_count(tmp_path):
    make_open_render(tmp_path, age_s=600)
    other = make_open_render(tmp_path / "elsewhere", "live-2", age_s=600)
    d = tmp_path / "live"
    for procs in ([vray_on(other)], [vray_on(d, "explorer.exe")]):
        r = rn.read_run(d, procs=procs)
        assert r.status == "SEM_MANIFESTO"


def test_closed_spans_without_a_manifest_are_not_in_progress(tmp_path):
    d = make_open_render(tmp_path, closed=True)
    r = rn.read_run(d, procs=[vray_on(d)])
    assert r.status == "SEM_MANIFESTO" and any("não publicou" in p for p in r.problems)


def test_a_render_pass_does_not_count_as_build_evidence_for_a_pr(tmp_path):
    make_render(tmp_path)
    ok, why = approvals.evidence_for(approvals.ENGINE_REPO, HEAD, rn.collect_runs(tmp_path, now=NOW.timestamp()))
    assert ok is False and "nenhuma execução" in why


def _card(bar, s):
    bar.on_snapshot(s)
    bar.toggle_details()
    bar.details.toggle_full_mode()
    return bar.details.operations.cards["runs"].text()


def test_the_card_says_render_finished_and_in_progress_in_words(gui, tmp_path):  # noqa: F811
    bar, app, tmp = gui
    make_render(tmp_path / "runs", "feito")
    make_open_render(tmp_path / "runs", "andando")
    s = snap(tmp)
    s.runs = rn.collect_runs(tmp_path / "runs", procs=[], now=NOW.timestamp())
    text = _card(bar, s)
    assert "render concluído" in text and "tempo por imagem: cena.frente 504.9 s" in text
    assert "em andamento" in text and "sem relatório ainda" in text
    assert "evidencia conferida" not in next(line for line in s.diagnostic().splitlines() if "andando" in line)


@pytest.mark.parametrize("field, value", [("outputs", 1), ("outputs", True), ("outputs", "x")])
def test_a_wrong_type_in_the_render_manifest_is_a_problem_not_a_crash(tmp_path, field, value):
    d = make_render(tmp_path)
    m = json.loads((d / "render_manifest.json").read_text(encoding="utf-8"))
    m[field] = value
    (d / "render_manifest.json").write_text(json.dumps(m), encoding="utf-8")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert any(f"campo {field} ilegivel" in p for p in r.problems)


def test_a_wrong_type_in_the_report_checks_is_a_problem_not_a_crash(tmp_path):
    d = make_render(tmp_path)
    rep = json.loads((d / "render_report.json").read_text(encoding="utf-8"))
    rep["checks"] = 1
    (d / "render_report.json").write_text(json.dumps(rep), encoding="utf-8")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert any("campo checks ilegivel" in p for p in r.problems)


def test_one_run_that_cannot_be_read_does_not_hide_the_others(tmp_path, monkeypatch):
    make_render(tmp_path, "boa")
    make_render(tmp_path, "ruim")
    real = rn.read_run

    def explode(d, **kw):
        if d.name == "ruim":
            raise TypeError("boom")
        return real(d, **kw)
    monkeypatch.setattr(rn, "read_run", explode)
    by_id = {r.run_id: r for r in rn.collect_runs(tmp_path, now=NOW.timestamp()).runs}
    assert by_id["boa"].verdict == "PASS" and by_id["ruim"].status == "MANIFEST_ILEGIVEL"


def test_a_report_that_disagrees_with_the_manifest_is_flagged(tmp_path):
    d = make_render(tmp_path)
    m = json.loads((d / "render_manifest.json").read_text(encoding="utf-8"))
    m["status"], m["verdict"] = "FAILED", "FAIL"
    (d / "render_manifest.json").write_text(json.dumps(m), encoding="utf-8")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert any("difere do relatório" in p for p in r.problems) and any("status FAILED" in p for p in r.problems)


def test_a_process_with_unreadable_or_relative_command_line_is_not_proof(tmp_path):
    d = make_open_render(tmp_path, age_s=600)
    blind = Proc(1, 0, "vray.exe", "")
    relative = Proc(2, 0, "vray.exe", "vray.exe -sceneFile=runs\\live\\scenes\\cena_frente.vrscene")
    assert rn.read_run(d, procs=[blind, relative]).status == "SEM_MANIFESTO"


def test_sketchup_counts_only_when_the_engine_started_it(tmp_path):
    d = make_open_render(tmp_path, age_s=600)
    by_hand = Proc(3, 0, "SketchUp.exe", f'"C:\\x\\SketchUp.exe" "{d.resolve()}\\work\\render_copy.skp"')
    by_engine = Proc(4, 0, "SketchUp.exe", by_hand.cmdline + " -RubyStartup job.rb")
    assert rn.read_run(d, procs=[by_hand]).status == "SEM_MANIFESTO"
    r = rn.read_run(d, procs=[by_engine])
    assert r.status == "EM_ANDAMENTO" and "processo vivo desta execução" in r.note


def test_the_reason_gives_found_and_read_and_always_names_an_empty_folder(tmp_path):
    for i in range(3):
        make_render(tmp_path / "a", f"r{i}")
    (tmp_path / "vazia").mkdir()
    view = rn.collect_runs([tmp_path / "a", tmp_path / "vazia"], limit=2, now=NOW.timestamp())
    assert view.reason.startswith("3 execucao(oes) encontrada(s), 2 lida(s)") and str(tmp_path / "vazia") in view.reason


@pytest.mark.parametrize("folder", ["live-2", "LIVE-2"], ids=["sibling", "sibling-uppercase"])
def test_a_sibling_whose_name_starts_the_same_does_not_prove_this_run(tmp_path, folder):
    """`runs/live` e `runs/live-2` lado a lado: o processo de uma não é prova de vida da outra."""
    make_open_render(tmp_path, "live", age_s=600)
    sibling = make_open_render(tmp_path, "live-2", age_s=600)
    cmd = f'vray.exe -sceneFile={str(sibling.resolve().parent / folder)}\\scenes\\a.vrscene'
    view = rn.collect_runs(tmp_path, now=NOW.timestamp(), procs=[Proc(7, 1, "vray.exe", cmd)])
    assert {r.run_id: r.status for r in view.runs} == {"live": "SEM_MANIFESTO", "live-2": "EM_ANDAMENTO"}


def test_the_same_folder_in_another_case_is_the_same_folder_on_windows(tmp_path):
    d = make_open_render(tmp_path, "live", age_s=600)
    cmd = f"vray.exe -sceneFile={str(d.resolve()).upper()}\\SCENES\\A.VRSCENE"
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp(), procs=[Proc(7, 1, "vray.exe", cmd)]).runs
    assert r.status == "EM_ANDAMENTO"


def test_a_coherent_failed_render_is_read_as_failed_without_other_problems(tmp_path):
    make_render(tmp_path, verdict="FAIL")
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp()).runs
    assert (r.status, r.verdict, r.problems) == ("OK", "FAIL", [])
    assert r.failed_checks == ["cena.frente.size: esperado [10, 10], medido [10, 10]"]


@pytest.mark.parametrize("age, alive, origin", [(600, True, "processo vivo desta execução: vray.exe (PID 4321)"),
                                                (10, False, "arquivo recente: spans gravados há 10 s")],
                         ids=["process", "recent-file"])
def test_the_card_says_where_the_proof_of_life_came_from(gui, tmp_path, age, alive, origin):  # noqa: F811
    bar, app, tmp = gui
    d = make_open_render(tmp_path / "runs", "andando", age_s=age)
    s = snap(tmp)
    s.runs = rn.collect_runs(tmp_path / "runs", now=NOW.timestamp(), procs=[vray_on(d)] if alive else [])
    text = _card(bar, s)
    assert origin in text and "manifesto sai no fim" not in text


def test_the_waterfall_agrees_with_the_card_after_the_collection(tmp_path):
    make_open_render(tmp_path, age_s=115)
    (r,) = rn.collect_runs(tmp_path, now=NOW.timestamp(), procs=[]).runs
    later = NOW + dt.timedelta(seconds=30)                       # a tela desenha depois: não muda o que a coleta provou
    assert r.status == "EM_ANDAMENTO" and [row.state for row in tv.build_waterfall(r.spans, later).rows] == ["live"]
