"""Provedor aposentado (ADR 0015, Codex em 2026-12-11): fora da descoberta, do seletor e da barra; lancar RECUSA com o
motivo; o que ele gravou antes continua legivel."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys

import pytest

from agent_bar.platform.retired import RETIRED, retired_executable, retired_provider

T = 10.0


def test_codex_is_registered_as_retired_with_a_reason_and_date():
    r = retired_provider("codex")
    assert r is not None and r.since == "2026-12-11" and "ADR 0015" in r.reason
    assert retired_provider("codex-cli") is r and retired_provider("codex-acp") is r


@pytest.mark.parametrize("exe", ["codex", "codex-acp", "CODEX.EXE", "codex-acp.cmd", r"C:\npm\codex.cmd",
                                 "/usr/local/bin/codex-acp"])
def test_every_spelling_of_a_retired_executable_is_recognised(exe):
    assert retired_executable(exe) is not None


@pytest.mark.parametrize("exe", ["claude-agent-acp", "claude", "ollama", sys.executable, "codexify", "my-codex-tool"])
def test_active_or_unrelated_executables_are_not_retired(exe):
    assert retired_executable(exe) is None and retired_provider(exe) is None


def test_the_registry_is_generic_not_a_codex_branch():
    assert all(r.provider_ids and r.executables and r.reason for r in RETIRED)


@pytest.mark.parametrize("argv0", ["codex-acp", "codex.cmd"])
def test_launching_a_retired_agent_is_refused_with_the_reason_even_when_installed(tmp_path, argv0):
    from agent_bar.cockpit import acp
    from agent_bar.cockpit.acp import AcpClient, AcpError
    installed = tmp_path / argv0                                             # existe no disco: a recusa vem antes da busca
    installed.write_text("@echo off\n", encoding="utf-8")
    c = AcpClient([str(installed)], tmp_path)
    try:
        with pytest.raises(AcpError) as ei:
            c.start().result(T)
        assert ei.value.code == "RETIRED" and "ADR 0015" in ei.value.message
        assert ei.value.data == {"agent": "codex", "since": "2026-12-11"}
        assert acp.classify(ei.value) == "retired" and c.proc is None    # nenhum processo foi criado
    finally:
        c.close().result(T)


# -- historico: o que o Codex gravou antes continua legivel -----------------------------------------------------------
def test_an_old_heartbeat_from_a_codex_session_still_reads(tmp_path):
    from agent_bar.session_heartbeats import SCHEMA, heartbeat_view, read_heartbeats
    p = tmp_path / "events.db"
    rec = {"schema": SCHEMA, "session_id": "P2S-OLD-REVIEW", "ts": "2026-11-20T12:00:00Z", "activity_state": "IDLE",
           "agents": ["codex"], "current_task": "revisar PR (registro antigo)"}
    with sqlite3.connect(p) as db:
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, event_type TEXT, payload TEXT)")
        db.execute("INSERT INTO events(event_type,payload) VALUES('SESSION_HEARTBEAT',?)", (json.dumps(rec),))
    got = read_heartbeats(p)
    assert got["P2S-OLD-REVIEW"]["agents"] == ["codex"]
    v = heartbeat_view(got["P2S-OLD-REVIEW"], dt.datetime(2026, 11, 20, 12, 0, 30, tzinfo=dt.UTC))
    assert v.agents == ("codex",) and v.task == "revisar PR (registro antigo)"


def test_an_old_governance_run_by_codex_still_projects(tmp_path):
    from agent_bar.observability import collect_observation
    from tests.support.event_store import EventStore
    gov = tmp_path / "governance"
    gov.mkdir()
    store = EventStore(gov / "event_store.db", clock=lambda: 1_800_000_000.0)
    pr_id, _ = store.publish("PR_OPENED", "pr-9", "pr:9", {"pr": 9})
    task_id, _ = store.publish("REVIEW_REQUESTED", "review-9", "pr:9", {"pr": 9}, parent_event_id=pr_id)
    out = gov / "review.stdout.log"
    out.write_text("old codex review\n", encoding="utf-8")
    store.run_started(task_id, "codex", ["codex", "review"], gov, 4321, out, gov / "missing.stderr.log")
    o = collect_observation(db_path=gov / "event_store.db", now=1_800_000_010.0)
    assert o.source == "lido" and "old codex review" in o.terminal


def test_the_platform_adapter_keeps_the_retirement_reason(tmp_path):
    from agent_bar.platform.acp_adapter import AcpAdapter
    from agent_bar.platform.adapter import ProviderUnavailable
    exe = tmp_path / "codex-acp.cmd"
    exe.write_text("@echo off\n", encoding="utf-8")
    with pytest.raises(ProviderUnavailable) as ei:
        AcpAdapter([str(exe)], tmp_path, provider_id="codex-acp", display_name="Codex (ACP)").connect(timeout=T)
    assert "RETIRED" in str(ei.value) and "ADR 0015" in str(ei.value)
