"""Atividade separada da conexao (P2S-AGENT-BAR-ACTIVITY-INDICATORS-001). So evidencia real; fixtures sinteticas."""
from __future__ import annotations

import datetime as dt
import os

from agent_bar import collectors as col
from agent_bar.activity import Activity, AgentActivity, claude_activity, github_activity
from agent_bar.collectors import Proc
from agent_bar.models import Level, PrQueue, PrRow
from agent_bar.p2s_sessions import LockRow, P2SView, SessionRow

NOW = 2_000_000_000.0


def _touch(root, rel: str, age_s: float):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("{}\n", encoding="utf-8")
    os.utime(f, (NOW - age_s, NOW - age_s))


def test_open_claude_without_recent_transcript_is_idle_not_running(tmp_path):
    _touch(tmp_path, "p1/a.jsonl", 600)
    a = claude_activity(tmp_path, sessions_alive=3, now=NOW)
    assert a.state is Activity.IDLE and a.running == 0


def test_transcript_written_inside_window_is_running_with_count(tmp_path):
    _touch(tmp_path, "p1/a.jsonl", 5)
    _touch(tmp_path, "p2/b.jsonl", 29)
    _touch(tmp_path, "p2/c.jsonl", 31)
    a = claude_activity(tmp_path, now=NOW)
    assert a.state is Activity.RUNNING and a.running == 2 and a.last_heartbeat == NOW - 5


def test_background_task_output_counts_as_background_running(tmp_path):
    proj, tasks = tmp_path / "projects", tmp_path / "tasks"
    _touch(proj, "p1/a.jsonl", 900)
    _touch(tasks, "x/y/tasks/t1.output", 3)
    a = claude_activity(proj, tasks, now=NOW)
    assert a.state is Activity.BACKGROUND_RUNNING and a.background == 1 and a.running == 1


def test_session_waiting_for_held_sketchup_lock_is_waiting_resource(tmp_path):
    _touch(tmp_path, "p1/a.jsonl", 900)
    t = dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc)
    p2s = P2SView(root="r", sessions=[SessionRow("F", "t", "não declarado", t, "esperando o SketchUp liberar")],
                  locks=[LockRow("sketchup.lock", "D", t)])
    a = claude_activity(tmp_path, p2s=p2s, now=NOW)
    assert a.state is Activity.WAITING_RESOURCE and a.waiting == 1


def test_waiting_text_without_held_lock_is_not_waiting_resource(tmp_path):
    _touch(tmp_path, "p1/a.jsonl", 900)
    t = dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc)
    p2s = P2SView(root="r", sessions=[SessionRow("F", "t", "não declarado", t, "esperando o SketchUp")])
    assert claude_activity(tmp_path, p2s=p2s, now=NOW).state is Activity.IDLE


def test_missing_background_dir_is_unknown_not_zero(tmp_path):
    _touch(tmp_path, "p1/a.jsonl", 900)
    a = claude_activity(tmp_path, tmp_path / "sem-tasks", now=NOW)
    assert a.state is Activity.UNKNOWN and any(ln.startswith("segundo plano: ?") for ln in a.lines)
    _touch(tmp_path, "p1/b.jsonl", 1)                                    # transcricao viva ainda prova RUNNING
    assert claude_activity(tmp_path, tmp_path / "sem-tasks", now=NOW).state is Activity.RUNNING


def test_unreadable_transcripts_are_unknown(tmp_path):
    assert claude_activity(tmp_path / "nao-existe", now=NOW).state is Activity.UNKNOWN


def test_old_reading_becomes_stale_and_stops_spinning():
    a = AgentActivity(Activity.RUNNING, running=2, at=NOW - 500)
    s = a.aged(NOW, 120)
    assert s.state is Activity.STALE and s.running == 0
    assert AgentActivity(Activity.UNKNOWN, at=NOW - 500).aged(NOW, 120).state is Activity.UNKNOWN


def test_open_prs_are_not_github_activity():
    q = PrQueue(rows=[PrRow(1, "t", "https://github.com/o/r/pull/1", "aguarda", repo="o/r")], synced="x")
    a = github_activity([], None, "x", queue=q, self_pid=1, now=NOW)
    assert a.state is Activity.IDLE and "aguardando revisão: 1" in a.lines[0]


def test_local_git_and_bar_own_gh_are_not_github_operations():
    procs = [Proc(10, 5, "git.exe", "git status"), Proc(11, 1, "gh.exe", "gh api graphql")]
    assert github_activity(procs, None, "x", self_pid=1, now=NOW).state is Activity.IDLE


def test_push_or_gh_from_others_is_github_running():
    procs = [Proc(10, 5, "git.exe", "git push origin x"), Proc(12, 7, "gh.exe", "gh pr merge 3")]
    a = github_activity(procs, None, "x", self_pid=1, now=NOW)
    assert a.state is Activity.RUNNING and a.running == 2 and any("merges/pushes" in ln for ln in a.lines)


def test_rate_limit_and_failure_and_unknown():
    assert github_activity([], "API rate limit exceeded", None, self_pid=1).state is Activity.RATE_LIMITED
    assert github_activity([], "HTTP 502", None, self_pid=1).state is Activity.FAILED
    assert github_activity(None, None, None, self_pid=1).state is Activity.UNKNOWN


def test_connection_does_not_depend_on_activity():
    assert col.collect_claude([], installed=lambda: True, login=True).level is Level.GREEN


def test_engine_runs_come_from_live_processes_only():
    from agent_bar.activity import engine_runs
    procs = [Proc(1, 0, "SketchUp.exe", '"C:\SU\SketchUp.exe" a.skp', "2030-01-01T10:00:00Z"),
             Proc(2, 0, "vray.exe", "vray.exe -sceneFile=x.vrscene", "2030-01-01T10:05:00Z"),
             Proc(3, 0, "ollama.exe", "ollama.exe serve"),
             Proc(4, 0, "python.exe", "python -m pytest -q", "2030-01-01T10:06:00Z"),
             Proc(5, 4, "python.exe", "python -m pytest worker"),
             Proc(6, 0, "python.exe", "python app.py")]
    runs = {r.kind: r for r in engine_runs(procs)}
    assert set(runs) == {"sketchup", "vray", "tests"}                    # ollama serve sem runner nao e execucao
    assert runs["sketchup"].exe == "C:\SU\SketchUp.exe" and runs["tests"].label == "Testes (pytest)"
    assert runs["vray"].started == dt.datetime(2030, 1, 1, 10, 5, tzinfo=dt.timezone.utc).timestamp()
    assert engine_runs(None) is None


def test_elapsed_text_is_short_and_honest():
    from agent_bar.activity import elapsed_text
    assert [elapsed_text(x) for x in (42, 187, 3753, None, -5)] == ["42s", "3:07", "1:02:33", "?", "0s"]


def test_pytest_rule_counts_only_test_runs():
    from agent_bar.activity import runs_pytest
    assert runs_pytest("python -m pytest -q") and runs_pytest('"C:\v\Scripts\pytest.exe" tests')
    assert not runs_pytest("python -m pip install pytest") and not runs_pytest("python -m pip install pytest-xdist")
    assert not runs_pytest("python app.py --name pytest")
