"""MC-11: the waterfall tells only what the engine measured; concurrent time is not summed, absent is a dash, text is escaped."""
import datetime as dt
import json
import os

from agent_bar import trace_view as T

T0 = dt.datetime(2026, 12, 6, 12, 0, 0, tzinfo=dt.timezone.utc)
NOW = T0 + dt.timedelta(seconds=100)


def _iso(s: float) -> str:
    return (T0 + dt.timedelta(seconds=s)).isoformat().replace("+00:00", "Z")


def _line(event, span_id, a, b=None, **kw):
    r = {"schema": T.SCHEMA, "event": event, "trace_id": "run1", "span_id": span_id, "name": kw.pop("name", span_id),
         "stage": kw.pop("stage", span_id), "start_ts": _iso(a), "end_ts": None if b is None else _iso(b),
         "outcome": "ok" if b is not None else None, "parent_span_id": kw.pop("parent", None), **kw}
    return json.dumps(r)


def _write(tmp_path, *lines):
    f = tmp_path / T.SPANS_FILE
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(f, (T0.timestamp(), T0.timestamp()))                                # mtime controlado: o teste não depende do relógio real
    return T.read_engine_spans(tmp_path)


def test_missing_or_garbage_file_is_unknown_not_zero(tmp_path):
    assert T.read_engine_spans(tmp_path) == []
    assert "sem spans" in T.waterfall_html(T.build_waterfall([], NOW))
    assert _write(tmp_path, "not json", json.dumps({"schema": "other"}), json.dumps([1])) == []


def test_started_and_finished_lines_pair_up(tmp_path):
    spans = _write(tmp_path, _line("span_started", "a", 0), _line("span_finished", "a", 0, 10))
    assert len(spans) == 1 and spans[0]["end"] and spans[0]["outcome"] == "OK"


def test_cpu_gpu_union_critical_path_and_per_camera(tmp_path):
    spans = _write(
        tmp_path,
        _line("span_finished", "root", 0, 60, name="run"),
        _line("span_finished", "build", 0, 10, parent="root"),
        _line("span_finished", "r1", 10, 40, parent="root", stage="render", camera="cam1", vray_mode="gpu"),
        _line("span_finished", "r2", 12, 30, parent="root", stage="render", camera="cam2", vray_mode="gpu"),
        _line("span_finished", "export", 40, 45, parent="root"))
    w = T.build_waterfall(spans, NOW)
    assert w.total_s == 60 and w.by_mode["gpu"] == 30 and w.by_mode["cpu"] is None       # cam2 está dentro de cam1: não soma 48
    assert [c[0] for c in w.cameras] == ["cam1", "cam2"] and "insuficiente" in w.percentile_note
    assert any(r.critical and r.name == "run" for r in w.rows) and [r.depth for r in w.rows][:2] == [0, 1]
    html = T.waterfall_html(w)
    assert "CPU —" in html and "GPU 30.0 s" in html and "não é somado" in html


def test_open_span_is_live_when_fresh_and_unconfirmed_when_the_file_stopped(tmp_path):
    spans = _write(tmp_path, _line("span_started", "x", 90))
    assert T.build_waterfall(spans, T0 + dt.timedelta(seconds=100)).rows[0].state == "live"
    stale = T.build_waterfall(spans, T0 + dt.timedelta(seconds=1000))
    assert stale.rows[0].state == "stale" and "sem confirmação" in stale.note and stale.total_s is None
    assert "em curso" not in T.waterfall_html(stale)


def test_percentiles_only_with_enough_cameras(tmp_path):
    lines = [_line("span_finished", f"r{i}", i * 10, i * 10 + 5 + i, stage="render", camera=f"c{i}", vray_mode="cpu") for i in range(5)]
    w = T.build_waterfall(_write(tmp_path, *lines), NOW)
    assert "mediana" in w.percentile_note and "n=5" in w.percentile_note and w.by_mode["gpu"] is None


def test_file_text_is_escaped_and_oversize_file_is_ignored(tmp_path):
    spans = _write(tmp_path, _line("span_finished", "a", 0, 5, name="<script>alert(1)</script>"))
    assert "<script>" not in T.waterfall_html(T.build_waterfall(spans, NOW))
    (tmp_path / T.SPANS_FILE).write_bytes(b"x" * (T.MAX_BYTES + 1))
    assert T.read_engine_spans(tmp_path) == []


def test_parent_cycle_does_not_hang(tmp_path):
    spans = _write(tmp_path, _line("span_finished", "a", 0, 5, parent="b"), _line("span_finished", "b", 0, 5, parent="a"))
    assert len(T.build_waterfall(spans, NOW).rows) == 2


def test_hostile_fields_are_coerced_and_unknown_outcome_is_not_green(tmp_path):
    bad = json.loads(_line("span_finished", "a", 0, 5))
    bad.update(parent_span_id=["x"], vray_mode="CUDA", name="n" * 5000, outcome="weird")
    spans = _write(tmp_path, json.dumps(bad))
    assert spans[0]["parent_span_id"] is None and spans[0]["vray_mode"] is None and len(spans[0]["name"]) == T.MAX_TEXT
    w = T.build_waterfall(spans, NOW)
    assert w.rows[0].state == "unknown" and "sem resultado" in T.waterfall_html(w)


def test_truncation_is_said_and_repeated_renders_of_one_camera_do_not_unlock_percentiles(tmp_path):
    lines = [_line("span_finished", f"s{i:04d}", i, i + 1) for i in range(T.MAX_SPANS + 3)]
    spans = _write(tmp_path, *lines)
    assert spans.dropped == 3 and "fora" in T.build_waterfall(spans, T0 + dt.timedelta(seconds=10_000)).note
    same = [_line("span_finished", f"r{i}", i * 10, i * 10 + 4, stage="render", camera="cam1", vray_mode="cpu") for i in range(6)]
    assert "insuficiente" in T.build_waterfall(_write(tmp_path, *same), NOW).percentile_note


def test_render_without_stated_mode_counts_as_unknown_and_rows_are_capped(tmp_path):
    r = [_line("span_finished", "r1", 0, 5, stage="render", camera="c")] + [_line("span_finished", f"x{i}", 10 + i, 11 + i) for i in range(50)]
    w = T.build_waterfall(_write(tmp_path, *r), NOW)
    assert w.by_mode["unknown"] == 5 and w.by_mode["cpu"] is None
    assert "linha(s) não mostradas" in T.waterfall_html(w)


def _run(spans):
    from types import SimpleNamespace
    return SimpleNamespace(spans=spans)


def test_live_vray_mode_reads_a_fresh_open_span_and_never_guesses(tmp_path):
    gpu = _write(tmp_path, _line("span_started", "r1", 0, name="render", stage="render", camera="c1", vray_mode="gpu"))
    assert T.live_vray_mode([_run(gpu)], NOW) == "gpu"
    assert T.live_vray_mode(type("RV", (), {"runs": [_run(gpu)]})(), NOW) == "gpu"          # RunsView
    assert T.live_vray_mode([_run(gpu)], T0 + dt.timedelta(hours=3)) is None               # arquivo parado = sem confirmação
    closed = _write(tmp_path, _line("span_started", "r1", 0, name="render", stage="render", camera="c1", vray_mode="gpu"),
                    _line("span_finished", "r1", 0, 5, name="render", stage="render", camera="c1", vray_mode="gpu"))
    assert T.live_vray_mode([_run(closed)], NOW) is None
    unknown = _write(tmp_path, _line("span_started", "r1", 0, name="render", stage="render", camera="c1", vray_mode="unknown"))
    assert T.live_vray_mode([_run(unknown)], NOW) is None
    mixed = _write(tmp_path, _line("span_started", "r1", 0, name="a", stage="render", camera="c1", vray_mode="gpu"),
                   _line("span_started", "r2", 1, name="b", stage="render", camera="c2", vray_mode="cpu"))
    assert T.live_vray_mode([_run(mixed)], NOW) is None
    assert T.live_vray_mode([], NOW) is None and T.live_vray_mode([_run([])], NOW) is None


def test_render_progress_n_of_total_only_with_a_declared_total_else_indeterminate(tmp_path):
    ok = _line("span_finished", "r1", 0, 5, name="a", stage="render", camera="c1", unit_total=3, unit_index=1)
    live = _line("span_started", "r2", 6, name="b", stage="render", camera="c2", unit_total=3, unit_index=2)
    with_total = _write(tmp_path, ok, live)
    assert T.render_progress([_run(with_total)], NOW) == "Render 1/3"
    no_total = _write(tmp_path, _line("span_finished", "r1", 0, 5, name="a", stage="render", camera="c1"),
                      _line("span_started", "r2", 6, name="b", stage="render", camera="c2"))
    assert T.render_progress([_run(no_total)], NOW) == "Render: 1 câmera concluída"
    mixed = _write(tmp_path, _line("span_started", "r1", 0, name="a", stage="render", camera="c1", unit_total=3),
                   _line("span_started", "r2", 1, name="b", stage="render", camera="c2", unit_total=4))
    assert T.render_progress([_run(mixed)], NOW) == "Render: 0 câmeras concluídas"          # totais discordantes: nada de n/N
    closed = _write(tmp_path, ok)
    assert T.render_progress([_run(closed)], NOW) is None and T.render_progress([], NOW) is None
    assert T.render_progress([_run(with_total)], T0 + dt.timedelta(hours=3)) is None    # arquivo parado = sem confirmação
    bad = _write(tmp_path, _line("span_started", "r1", 0, name="a", stage="render", camera="c1", unit_total=True))
    assert T.render_progress([_run(bad)], NOW) == "Render: 0 câmeras concluídas"


def test_render_progress_never_shows_done_above_total_and_rejects_bad_totals(tmp_path):
    lines = [_line("span_finished", f"r{i}", i * 2, i * 2 + 1, name=f"c{i}", stage="render", camera=f"c{i}", unit_total=3) for i in range(4)]
    lines.append(_line("span_started", "r9", 9, name="c9", stage="render", camera="c9", unit_total=3))
    assert T.render_progress([_run(_write(tmp_path, *lines))], NOW) == "Render: 4 câmeras concluídas"       # 4 > 3: indeterminado
    other = _line("span_finished", "x", 0, 1, name="x", stage="export", camera="cx")                        # não-render não conta
    live = _line("span_started", "r1", 2, name="a", stage="render", camera="c1", unit_total=2)
    assert T.render_progress([_run(_write(tmp_path, other, live))], NOW) == "Render 0/2"
    for bad in (0, -1, 10_001, 2.5, "3"):
        got = T.render_progress([_run(_write(tmp_path, _line("span_started", "r1", 0, name="a", stage="render", camera="c1", unit_total=bad)))], NOW)
        assert got == "Render: 0 câmeras concluídas", bad


def test_run_in_progress_without_manifest_is_listed_and_shows_render_progress(tmp_path):
    from agent_bar.runs import collect_runs
    run = tmp_path / "live-1"
    run.mkdir()
    _write(run, _line("span_started", "r1", 0, name="entardecer_frente", stage="render", camera="frente",
                      vray_mode="cpu", unit_index=1, unit_total=3))
    view = collect_runs(tmp_path, now=T0.timestamp() + 2)
    assert view.runs and view.runs[0].status == "EM_ANDAMENTO" and view.runs[0].problems == []   # span aberto, arquivo recente
    assert T.render_progress(view, T0 + dt.timedelta(seconds=2)) == "Render 0/3"
    assert T.live_vray_mode(view, T0 + dt.timedelta(seconds=2)) == "cpu"


def test_dir_without_manifest_or_spans_is_still_not_a_run(tmp_path):
    from agent_bar.runs import collect_runs
    (tmp_path / "empty").mkdir()
    assert collect_runs(tmp_path).state == "sem_dados"
