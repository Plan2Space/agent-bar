"""MC-13/14/15 on the bar side: span/1.0 written by agent-runtime into a REAL EventStore are read back, read-only, as traces."""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("agent_runtime.span")
from agent_runtime.event_store import EventStore  # noqa: E402
from agent_runtime.span import emit_span  # noqa: E402

from agent_bar.observability import collect_observation  # noqa: E402
from agent_bar.operations_view import OperationsView  # noqa: E402

T0 = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)


def _t(s: float) -> datetime:
    return T0 + timedelta(seconds=s)


def _store(tmp_path: Path) -> EventStore:
    return EventStore(tmp_path / "events.sqlite")


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _job_trace(store, trace="gpu:S1", *, start=0.0):
    emit_span(store, trace, f"gpu_queue_wait:GPU-1:{int(start)}", "gpu_queue_wait", _t(start), end=_t(start + 12), outcome="OK",
              category="queue_wait", resource="gpu", session_id="S1")
    emit_span(store, trace, f"gpu_lease:GPU-1:{int(start)}", "gpu_lease", _t(start + 12), end=_t(start + 72), outcome="OK",
              resource="gpu", session_id="S1")
    emit_span(store, trace, f"local_job:t-a{int(start)}", "local_job", _t(start + 13), end=_t(start + 70), outcome="OK",
              resource="ollama", session_id="S1")


def test_a_real_trace_is_read_back_with_queue_wait_processing_and_names(tmp_path):
    store = _store(tmp_path)
    _job_trace(store)
    o = collect_observation(db_path=tmp_path / "events.sqlite", now=1.0e9)
    assert o.source == "lido" and len(o.traces) == 1
    t = o.traces[0]
    assert t.trace_id == "gpu:S1" and t.sessions == ("S1",) and t.resources == ("gpu", "ollama")
    assert t.summary["queue_wait_s"] == pytest.approx(12.0) and t.summary["lock_wait_s"] is None   # nothing measured = unknown, not 0
    assert t.summary["total_s"] == pytest.approx(72.0)                                             # wall clock, overlaps not summed
    assert [s["name"] for s in t.spans] == ["gpu_queue_wait · gpu", "gpu_lease · gpu", "local_job · ollama"]


def test_the_closed_version_of_a_span_wins_and_an_open_one_stays_out_of_the_totals(tmp_path):
    store = _store(tmp_path)
    emit_span(store, "tr", "a", "step", _t(0))                                                      # open
    emit_span(store, "tr", "a", "step", _t(0), end=_t(5), outcome="OK")                             # later closed
    emit_span(store, "tr", "b", "running", _t(6))                                                   # still open
    [t] = collect_observation(db_path=tmp_path / "events.sqlite").traces
    by_id = {s["span_id"]: s for s in t.spans}
    assert by_id["a"]["end"] is not None and by_id["b"]["end"] is None
    assert t.summary["total_s"] == pytest.approx(5.0) and t.summary["open_spans"] == ["b"]


def test_only_the_most_recent_traces_are_kept_newest_first(tmp_path):
    store = _store(tmp_path)
    for i in range(5):
        emit_span(store, f"tr{i}", "s", "n", _t(i * 100), end=_t(i * 100 + 1), outcome="OK")
    o = collect_observation(db_path=tmp_path / "events.sqlite")
    assert [t.trace_id for t in o.traces] == ["tr4", "tr3", "tr2"]


def test_an_invalid_span_payload_is_skipped_never_repaired(tmp_path):
    store = _store(tmp_path)
    emit_span(store, "tr", "ok", "n", _t(0), end=_t(1), outcome="OK")
    store.publish("SPAN", "span:bad:1", "trace:bad", {"schema": "span/1.0", "trace_id": "bad"}, aggregate_type="trace", producer="x")   # no span_id/start
    o = collect_observation(db_path=tmp_path / "events.sqlite")
    assert [t.trace_id for t in o.traces] == ["tr"]


def test_reading_traces_never_writes_the_event_store(tmp_path):
    store = _store(tmp_path)
    _job_trace(store)
    before = _digest(tmp_path / "events.sqlite")
    collect_observation(db_path=tmp_path / "events.sqlite")
    OperationsView._traces_html(collect_observation(db_path=tmp_path / "events.sqlite"))
    assert _digest(tmp_path / "events.sqlite") == before


def test_a_runtime_without_span_support_gives_no_traces_instead_of_breaking(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _job_trace(store)
    monkeypatch.setitem(sys.modules, "agent_runtime.span", None)                                    # `import` raises ImportError
    o = collect_observation(db_path=tmp_path / "events.sqlite")
    assert o.source == "lido" and o.traces == []


def test_the_card_text_shows_the_measured_summary_and_escapes_everything(tmp_path):
    store = _store(tmp_path)
    _job_trace(store, trace="<b>x</b>")
    o = collect_observation(db_path=tmp_path / "events.sqlite")
    html = OperationsView._traces_html(o)
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html                                # trace id is data, never markup
    assert "espera em fila 12.0 s" in html and "espera de lock —" in html and "processamento" in html
    assert "CPU × GPU" not in html                                                                  # that line belongs to render runs
    assert "local_job" in html and "gpu_lease" in html and "gpu_queue_wait" in html


def test_an_event_store_without_spans_says_so(tmp_path):
    _store(tmp_path)
    o = collect_observation(db_path=tmp_path / "events.sqlite")
    assert o.traces == []
    assert "Nenhum span do runtime" in OperationsView._traces_html(o)


def test_a_long_trace_shows_the_newest_spans_and_summarises_all_of_them(tmp_path):
    from agent_bar.runtime_traces import MAX_SPANS
    store = _store(tmp_path)
    n = MAX_SPANS + 15
    for i in range(n):
        emit_span(store, "gpu:S1", f"s{i:03d}", "local_job", _t(i * 10), end=_t(i * 10 + 5), outcome="OK", resource="ollama")
    [t] = collect_observation(db_path=tmp_path / "events.sqlite").traces
    ids = [s["span_id"] for s in t.spans]
    assert len(ids) == MAX_SPANS and ids[-1] == f"s{n - 1:03d}" and ids[0] == "s015"          # the NEWEST ones, not the first 60
    assert t.dropped == 15 and t.summary["processing_s"] == pytest.approx(n * 5.0)             # the summary still covers every span
    assert "mais antigo(s) fora da lista" in OperationsView._traces_html(collect_observation(db_path=tmp_path / "events.sqlite"))


def test_runtime_traces_do_not_show_render_lines_or_blame_a_file_for_an_open_span(tmp_path):
    store = _store(tmp_path)
    emit_span(store, "tr", "lease", "gpu_lease", _t(0), resource="gpu")                       # open: a lease still held
    html = OperationsView._traces_html(collect_observation(db_path=tmp_path / "events.sqlite"))
    assert "percentis" not in html and "câmera" not in html and "CPU × GPU" not in html
    assert "arquivo parado" not in html and "sem fim registrado no EventStore" in html
