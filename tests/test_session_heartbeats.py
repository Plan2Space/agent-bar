"""MC-05b (bar side): heartbeats are read read-only, the newest wins, hostile rows are skipped, and a session without a
heartbeat falls back to its CHECKPOINT with the source marked."""
import datetime as dt
import json
import sqlite3

from agent_bar.activity import Activity
from agent_bar.cockpit.ui.mission import SessionView, effective_state
from agent_bar.session_heartbeats import SCHEMA, heartbeat_view, merge_views, read_heartbeats

NOW = dt.datetime(2026, 12, 6, 12, 0, 30, tzinfo=dt.timezone.utc)


def _db(tmp_path, payloads):
    p = tmp_path / "events.db"
    with sqlite3.connect(p) as db:
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, event_type TEXT, payload TEXT)")
        for pl in payloads:
            db.execute("INSERT INTO events(event_type,payload) VALUES('SESSION_HEARTBEAT',?)",
                       (pl if isinstance(pl, str) else json.dumps(pl),))
        db.execute("INSERT INTO events(event_type,payload) VALUES('OTHER','{}')")
    return p


def _rec(**kw):
    base = {"schema": SCHEMA, "session_id": "P2S-S1-A-RENDER", "ts": "2026-12-06T12:00:00Z", "activity_state": "RUNNING"}
    base.update(kw)
    return base


def test_newest_heartbeat_per_session_by_instant(tmp_path):
    p = _db(tmp_path, [_rec(ts="2026-12-06T12:00:00Z", activity_state="IDLE"),
                       _rec(ts="2026-12-06T12:00:10.500+00:00", activity_state="RUNNING"), _rec(session_id="B")])
    got = read_heartbeats(p)
    assert set(got) == {"P2S-S1-A-RENDER", "B"} and got["P2S-S1-A-RENDER"]["activity_state"] == "RUNNING"


def test_hostile_and_foreign_rows_are_skipped(tmp_path):
    deep = "[" * 5000 + "]" * 5000
    p = _db(tmp_path, [_rec(session_id="OK"), "not json", "[1,2]", deep, _rec(schema="session_heartbeat/9"),
                       _rec(session_id="  "), _rec(activity_state="FLYING"), _rec(ts="2026-12-06T12:00:00+03:00")])
    assert set(read_heartbeats(p)) == {"OK"}


def test_missing_or_unreadable_store_is_empty_and_never_created(tmp_path):
    missing = tmp_path / "nope.db"
    assert read_heartbeats(None) == {} and read_heartbeats(missing) == {} and not missing.exists()
    bad = tmp_path / "bad.db"
    bad.write_text("not a database")
    assert read_heartbeats(bad) == {}


def test_heartbeat_view_maps_fields_and_never_invents_progress():
    v = heartbeat_view(_rec(current_task="cam 3", progress_current=3, progress_total=8, progress_unit="câmeras",
                            started_at="2026-12-06T11:00:00Z", blocked_reason="gpu.lock", agents=["claude"]), NOW)
    assert v.source == "heartbeat" and v.task == "cam 3" and v.progress.text.startswith("38%")
    assert v.heartbeat_age_s == 30.0 and v.started is not None and v.waiting_reason == "gpu.lock"
    bare = heartbeat_view(_rec(progress_current=3), NOW)                      # sem unidade/total: nada de percentual
    assert bare.progress is None and bare.task is None and bare.started is None


def test_old_heartbeat_is_stale_not_running():
    old = heartbeat_view(_rec(ts="2026-12-06T11:00:00Z"), NOW)
    assert old.state is Activity.RUNNING and effective_state(old) is Activity.STALE


def test_merge_heartbeat_wins_checkpoint_is_the_fallback():
    cp_a = SessionView(id="P2S-S1-A-RENDER", name="RENDER", state=Activity.UNKNOWN, source="checkpoint")
    cp_b = SessionView(id="P2S-S1-B-GATES", name="GATES", state=Activity.WAITING_DEPENDENCY, source="checkpoint")
    out = merge_views([cp_a, cp_b], {"P2S-S1-A-RENDER": _rec(), "ONLY-HB": _rec(session_id="ONLY-HB")}, NOW)
    by = {v.id: v for v in out}
    assert by["P2S-S1-A-RENDER"].source == "heartbeat" and by["P2S-S1-B-GATES"].source == "checkpoint"
    assert by["ONLY-HB"].source == "heartbeat" and len(out) == 3
    assert [v.id for v in merge_views([cp_a], None, NOW)] == ["P2S-S1-A-RENDER"]


def test_dead_heartbeats_are_ignored_and_fall_back_to_the_checkpoint():
    cp = SessionView(id="P2S-S1-A-RENDER", name="RENDER", state=Activity.UNKNOWN, source="checkpoint")
    old = _rec(ts="2026-12-03T12:00:00Z")                                     # 3 dias antes de NOW
    out = merge_views([cp], {"P2S-S1-A-RENDER": old, "GONE": _rec(session_id="GONE", ts="2026-12-03T12:00:00Z")}, NOW)
    assert [(v.id, v.source) for v in out] == [("P2S-S1-A-RENDER", "checkpoint")]


def test_bar_strip_hides_old_running_and_idle_heartbeats():
    from agent_bar.session_views import bar_sessions
    hbs = {"OLD": _rec(session_id="OLD", ts="2026-12-03T12:00:00Z"), "IDLE": _rec(session_id="IDLE", activity_state="IDLE"),
           "LIVE": _rec(session_id="LIVE", ts="2026-12-06T12:00:20Z")}
    rows, extra = bar_sessions(None, NOW, hbs)
    assert [v.id for v in rows] == ["LIVE"] and extra == 0
