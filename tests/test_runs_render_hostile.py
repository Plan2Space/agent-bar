"""Arquivos ruins ou incoerentes de uma execução: nunca derrubam a coleta e nunca passam como resultado limpo."""
from __future__ import annotations

import json

import pytest

from agent_bar import runs as R
from tests.test_runs_render import NOW as CLOCK
from tests.test_runs_render import make_open_render, make_render

NOW = CLOCK.timestamp()


def _edit(run_dir, name, change):
    path = run_dir / name
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_absurdly_nested_spans_do_not_stop_the_collection(tmp_path):
    good = make_render(tmp_path, "run-good")
    (good / R.SPANS_FILE).write_text("[" * 100000, encoding="utf-8")
    view = R.collect_runs(tmp_path, now=NOW)
    assert [r.run_id for r in view.runs] == ["run-good"] and view.runs[0].spans == []


def test_dates_with_and_without_timezone_give_no_duration_instead_of_crashing(tmp_path):
    d = make_render(tmp_path, "run-tz")
    _edit(d, R.RENDER_MANIFEST, lambda m: m.update(started_at="2026-12-01T10:00:00", finished_at="2026-12-01T10:09:00Z"))
    assert R.read_run(d).duration_s is None


def test_the_clean_run_has_no_problems(tmp_path):
    assert R.read_run(make_render(tmp_path, "run-ok")).problems == []


@pytest.mark.parametrize("change, expected", [
    (lambda rep: rep.update(images={}), "não descreve"),
    (lambda rep: rep.update(images=5), "campo images ilegivel"),
    (lambda rep: next(iter(rep["images"].values())).update(png="zzz.png"), "não confere"),
    (lambda rep: next(iter(rep["images"].values())).update(png="renders/zzz.png"), "não confere"),
    (lambda rep: next(iter(rep["images"].values())).update(sha256="0" * 40), "sha256 do relatório difere"),
    (lambda rep: rep.update(checks=[{"id": "luz", "pass": False}]), "PASS com 1 verificação"),
], ids=["no-images", "wrong-type", "unknown-png", "unknown-path", "wrong-hash", "failed-check"])
def test_an_inconsistent_pass_report_is_flagged(tmp_path, change, expected):
    d = make_render(tmp_path, "run-x")
    _edit(d, R.RENDER_REPORT, change)
    assert any(expected in p for p in R.read_run(d).problems), R.read_run(d).problems


@pytest.mark.parametrize("status", [R.RUNNING, "SEM_MANIFESTO"])
def test_a_manifest_cannot_declare_itself_in_progress(tmp_path, status):
    d = make_render(tmp_path, "run-s")
    _edit(d, R.RENDER_MANIFEST, lambda m: m.update(status=status))
    r = R.read_run(d)
    assert r.status == "?" and any("não pode ter" in p for p in r.problems)


def test_a_spans_file_dated_in_the_future_is_not_proof_of_life(tmp_path):
    d = make_open_render(tmp_path, "run-future", age_s=-30 * 86400.0)
    r = R.read_run(d, now=NOW, procs=[])
    assert r.status == "SEM_MANIFESTO", r.note
    assert R.read_run(make_open_render(tmp_path, "run-now"), now=NOW, procs=[]).status == R.RUNNING
