"""MC-15 (MC-R38): EventStore and GPU arbiter queues, read only; absent is "not configured"/"unavailable", never empty."""
from __future__ import annotations

import hashlib
import sqlite3

from agent_bar import queues as Q
from agent_bar.observability import Observation
from agent_bar.resource_strip import strip_model

# schema of agent_runtime.gpu.arbiter._SCHEMA at agent-runtime 416a4856 (producer of peek(), MC-15)
ARBITER_SCHEMA = """
CREATE TABLE gpu_fence (gpu_uuid TEXT PRIMARY KEY, token INTEGER NOT NULL);
CREATE TABLE gpu_lease (
  gpu_uuid TEXT PRIMARY KEY, owner TEXT NOT NULL, token INTEGER NOT NULL, workload TEXT NOT NULL,
  vram_mib REAL NOT NULL, used_at_grant_mib REAL NOT NULL, pid INTEGER NOT NULL,
  granted_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL, pid_start INTEGER);
CREATE TABLE gpu_hold (
  gpu_uuid TEXT PRIMARY KEY, owner TEXT NOT NULL, baseline_mib REAL NOT NULL, since_ns INTEGER NOT NULL, why TEXT NOT NULL,
  recovered_since_ns INTEGER, last_ok_ns INTEGER);
CREATE TABLE gpu_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE gpu_oom (workload TEXT PRIMARY KEY, count INTEGER NOT NULL, until_ns INTEGER NOT NULL);
CREATE TABLE gpu_waiters (owner TEXT NOT NULL, workload TEXT NOT NULL, since_ns INTEGER NOT NULL,
  reason TEXT NOT NULL, PRIMARY KEY (owner, workload));
"""
S = 1_000_000_000
NOW = 1000 * S


def _arbiter(tmp_path, lease=True, waiters=2, oom=True, hold=False):
    db = tmp_path / "gpu.sqlite"
    with sqlite3.connect(db) as c:
        c.executescript(ARBITER_SCHEMA)
        c.execute("INSERT INTO gpu_state VALUES('gpu_uuid','GPU-1')")
        if lease:
            c.execute("INSERT INTO gpu_lease VALUES('GPU-1','vray-s1',7,'vray_gpu',6000,1000,42,?,?,NULL)", (NOW - 90 * S, NOW + S))
        if hold:
            c.execute("INSERT INTO gpu_hold VALUES('GPU-1','vray-s1',900,?,'settle',NULL,NULL)", (NOW - 5 * S,))
        for i in range(waiters):
            c.execute("INSERT INTO gpu_waiters VALUES(?,?,?,?)", (f"s{i}", "ollama", NOW - (30 - i) * S, "GPU_BUSY"))
        if oom:
            c.execute("INSERT INTO gpu_oom VALUES('ollama',1,?)", (NOW + 60 * S,))
            c.execute("INSERT INTO gpu_oom VALUES('old',1,?)", (NOW - S,))          # cool-off already over: not shown
    c.close()
    return db


def _obs(**counts):
    return Observation(source="lido", reason="lido", counts=counts, outbox_pending=1)


def test_peek_reads_holder_waiters_and_cool_off_with_ages(tmp_path):
    g = Q.peek_arbiter(_arbiter(tmp_path), clock_ns=lambda: NOW)
    assert g["available"] and g["gpu_uuid"] == "GPU-1"
    assert g["lease"] == {"owner": "vray-s1", "workload": "vray_gpu", "vram_mib": 6000.0, "held_s": 90.0,
                          "expires_in_s": 1.0, "expired": False}
    assert [(w["owner"], w["queued_s"]) for w in g["waiters"]] == [("s0", 30.0), ("s1", 29.0)]
    assert g["oom_cool_off"] == [{"workload": "ollama", "count": 1, "cool_off_s": 60.0}]


def test_peek_never_writes_or_creates(tmp_path):
    db = _arbiter(tmp_path)
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    Q.peek_arbiter(db, clock_ns=lambda: NOW)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["gpu.sqlite"]          # no journal/WAL left behind
    missing = tmp_path / "nope.sqlite"
    assert Q.peek_arbiter(missing)["available"] is False and not missing.exists()


def test_peek_carries_the_lease_expiry_for_a_future_and_a_past_expires_ns(tmp_path):
    db = _arbiter(tmp_path)                                                # granted NOW - 90 s, expires NOW + 1 s
    live = Q.peek_arbiter(db, clock_ns=lambda: NOW)["lease"]
    assert (live["expires_in_s"], live["expired"]) == (1.0, False)        # expires_ns in the future
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    gone = Q.peek_arbiter(db, clock_ns=lambda: NOW + 16 * S)["lease"]
    assert (gone["expires_in_s"], gone["expired"]) == (-15.0, True)       # expires_ns in the past: negative = how long ago
    assert gone["owner"] == "vray-s1" and gone["held_s"] == 106.0         # still the row in the file
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before          # an expired lease is reported, never cleaned up
    assert sorted(x.name for x in tmp_path.iterdir()) == ["gpu.sqlite"]
    edge = Q.peek_arbiter(db, clock_ns=lambda: NOW + S)["lease"]          # exactly at expires_ns: the arbiter's own boundary
    assert (edge["expires_in_s"], edge["expired"]) == (0.0, True)


def test_stamp_from_the_future_is_unknown_not_negative(tmp_path):
    g = Q.peek_arbiter(_arbiter(tmp_path), clock_ns=lambda: NOW - 100 * S)
    assert g["lease"]["held_s"] is None


def test_unreadable_database_is_unavailable_with_the_reason(tmp_path):
    bad = tmp_path / "gpu.sqlite"
    bad.write_bytes(b"not a database at all, just bytes" * 10)
    g = Q.peek_arbiter(bad)
    assert g["available"] is False and g["reason"]


def test_gpu_queue_not_configured_is_none_and_never_peeks():
    called = []
    assert Q.read_gpu_queue({}, peek=lambda p: called.append(p)) is None and not called
    assert Q.read_gpu_queue({Q.ARBITER_ENV: "  x.sqlite "}, peek=lambda p: {"available": True, "p": p.name})["p"] == "x.sqlite"


def test_store_counts_come_from_the_observation_and_unread_is_not_zero():
    q = Q.queue_view(_obs(PENDING=3, RUNNING=1, DLQ=2, DONE=9), None)
    assert (q.pending, q.running, q.dlq, q.outbox_pending) == (3, 1, 2, 1)
    u = Q.queue_view(Observation(), None)
    assert u.store == "indisponível" and u.pending is None


def test_strip_shows_queue_dlq_and_gpu_waiters(tmp_path):
    q = Q.queue_view(_obs(PENDING=3, DLQ=2), Q.peek_arbiter(_arbiter(tmp_path), clock_ns=lambda: NOW))
    m = strip_model(None, None, 2.0, None, q)
    assert m.visible and m.text.endswith("Fila 3 · DLQ 2 · GPU fila 2")
    assert "ocupado por vray-s1 (vray_gpu) há 90 s, 2 em espera" in m.tooltip


def test_strip_says_not_configured_and_unavailable_never_empty():
    parts, tips = Q.strip_parts(Q.queue_view(Observation(), None))
    assert parts == [] and "EventStore: Event Store não encontrado" in tips[0]
    assert tips[1] == f"Árbitro de GPU: não configurado ({Q.ARBITER_ENV})"        # the same words as the card row
    m2 = strip_model(None, None, 2.0, None, Q.queue_view(_obs(), {"available": False, "reason": "locked"}))
    assert "GPU fila —" in m2.text and "Árbitro de GPU: indisponível (locked)" in m2.tooltip


def test_strip_without_queues_is_unchanged():
    assert strip_model(None, None, 2.0).visible is False
    assert strip_model(None, None, 2.0, None, Q.queue_view(Observation(), None)).visible is False   # nada lido: oculta


def test_panel_rows_list_holder_hold_waiters_and_cool_off(tmp_path):
    g = Q.peek_arbiter(_arbiter(tmp_path, hold=True), clock_ns=lambda: NOW)
    rows = Q.panel_rows(Q.queue_view(_obs(PENDING=0), g))
    labels = [r[0] for r in rows]
    assert labels == ["EventStore", "GPU", "Retenção", "Espera 1", "Espera 2", "Resfriamento OOM"]
    assert rows[1] == ("GPU", "ocupada", "vray-s1 · vray_gpu · há 90 s")
    assert rows[5] == ("Resfriamento OOM", "ollama", "1 OOM · faltam 60 s")


def test_panel_rows_for_free_gpu_and_missing_sources(tmp_path):
    g = Q.peek_arbiter(_arbiter(tmp_path, lease=False, waiters=0, oom=False), clock_ns=lambda: NOW)
    assert Q.panel_rows(Q.queue_view(_obs(), g))[1] == ("GPU", "livre", "")
    assert Q.panel_rows(None) == [("EventStore", "sem leitura", "")]
    assert Q.panel_rows(Q.queue_view(_obs(), None))[-1] == ("Árbitro de GPU", "não configurado", Q.ARBITER_ENV)


def test_an_expired_lease_reads_vencida_never_ocupada_or_livre(tmp_path):
    db = _arbiter(tmp_path)
    q = Q.queue_view(_obs(PENDING=0), Q.peek_arbiter(db, clock_ns=lambda: NOW + 16 * S))
    assert Q.panel_rows(q)[1] == ("GPU", "vencida", "vray-s1 · vray_gpu · lease venceu há 15 s")
    tips = Q.strip_parts(q)[1]
    assert tips[1] == "Árbitro de GPU: lease vencida de vray-s1 (vray_gpu), venceu há 15 s, 2 em espera"
    late = Q.queue_view(_obs(), Q.peek_arbiter(db, clock_ns=lambda: NOW + 601 * S))
    assert Q.panel_rows(late)[1] == ("GPU", "vencida", "vray-s1 · vray_gpu · lease venceu há 10 min")
    held = Q.queue_view(_obs(), Q.peek_arbiter(db, clock_ns=lambda: NOW))           # one second before the expiry
    assert Q.panel_rows(held)[1] == ("GPU", "ocupada", "vray-s1 · vray_gpu · há 90 s")


def test_a_peek_without_the_expiry_fields_never_claims_an_expiry():
    lease = {"owner": "o", "workload": "w", "vram_mib": 1.0, "held_s": 5.0}         # producer older than agent-runtime #108
    g = {"available": True, "lease": lease, "hold": None, "waiters": [], "oom_cool_off": []}
    assert Q.panel_rows(Q.queue_view(_obs(), g))[1] == ("GPU", "ocupada", "o · w · há 5 s")
    g["lease"] = {**lease, "expired": True, "expires_in_s": None}                   # expired with no number: said, age unknown
    assert Q.panel_rows(Q.queue_view(_obs(), g))[1] == ("GPU", "vencida", "o · w · lease venceu há ?")


def test_queues_card_shows_vencida_for_an_expired_lease(tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel

    from agent_bar.panel_cards import BADGE_BUSY, QueuesCard
    QApplication.instance() or QApplication([])
    card = QueuesCard()
    card.set_queues(Q.queue_view(_obs(PENDING=2), Q.peek_arbiter(_arbiter(tmp_path), clock_ns=lambda: NOW + 16 * S)))
    texts = {x.text(): x for x in card.findChildren(QLabel)}
    assert "ocupada" not in texts and "livre" not in texts
    assert texts["vencida"].styleSheet() == BADGE_BUSY                    # read, and not a free GPU: yellow, not green or grey
    assert "vray-s1 · vray_gpu · lease venceu há 15 s" in texts
    card.deleteLater()


def test_queues_card_renders_badges(tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel

    from agent_bar.panel_cards import BADGE_BUSY, BADGE_UNKNOWN, QueuesCard
    QApplication.instance() or QApplication([])
    card = QueuesCard()
    card.set_queues(Q.queue_view(_obs(PENDING=2), Q.peek_arbiter(_arbiter(tmp_path), clock_ns=lambda: NOW)))
    texts = {x.text(): x for x in card.findChildren(QLabel)}
    assert texts["ocupada"].styleSheet() == BADGE_BUSY and "2 pendente(s)" in texts
    card.set_queues(None)
    texts = {x.text(): x for x in card.findChildren(QLabel)}
    assert texts["sem leitura"].styleSheet() == BADGE_UNKNOWN
    card.deleteLater()


def test_diagnostic_carries_the_queue_rows():
    from agent_bar.models import AgentStatus, Level, Snapshot
    a = AgentStatus("Claude", Level.GREEN, "ok", "")
    snap = Snapshot(at="t", claude=a, github=a, queues=Q.queue_view(_obs(PENDING=4), None))
    assert "filas: EventStore=4 pendente(s)" in snap.diagnostic() and "Árbitro de GPU=não configurado" in snap.diagnostic()
    assert "filas:" not in Snapshot(at="t", claude=a, github=a).diagnostic()


def test_the_example_local_env_carries_the_arbiter_key(tmp_path):
    """launchers/local.example.env is the template of a machine's local.env: the key the GPU queue reads is there,
    commented out, and the loader applies it once uncommented."""
    from pathlib import Path

    from agent_bar.startup import load_local_env
    example = (Path(__file__).resolve().parents[1] / "launchers" / "local.example.env").read_text(encoding="utf-8")
    (line,) = [ln for ln in example.splitlines() if ln.startswith(f"# {Q.ARBITER_ENV}=")]
    assert 'o arbitro de GPU aparece como "nao configurado"' in example            # the term the card and the tooltip use
    f = tmp_path / "local.env"
    f.write_text(line[2:] + "\n", encoding="utf-8")
    env: dict[str, str] = {}
    assert load_local_env(f, env) == [Q.ARBITER_ENV] and env[Q.ARBITER_ENV].endswith("gpu_arbiter.db")
