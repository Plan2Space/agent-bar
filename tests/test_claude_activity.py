"""Claude "trabalhando" vem de transcricao gravada agora, nunca de suposicao. Fixtures sinteticas."""
from __future__ import annotations

import os

from agent_bar import collectors as col
from agent_bar.models import Level

NOW = 2_000_000_000.0


def _jsonl(root, proj: str, name: str, age_s: float):
    d = root / proj
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text("{}\n", encoding="utf-8")
    os.utime(f, (NOW - age_s, NOW - age_s))


def test_counts_only_transcripts_written_inside_the_window(tmp_path):
    _jsonl(tmp_path, "p1", "a.jsonl", 5)
    _jsonl(tmp_path, "p1", "b.jsonl", 600)
    _jsonl(tmp_path, "p2", "c.jsonl", 29)
    assert col.claude_active_sessions(tmp_path, now=NOW) == 2


def test_missing_dir_counts_zero(tmp_path):
    assert col.claude_active_sessions(tmp_path / "nao-existe", now=NOW) == 0


def test_logged_in_and_writing_is_working_blue():
    s = col.collect_claude([], installed=lambda: True, login=True, active=2)
    assert s.level is Level.BLUE and s.label == "Trabalhando" and "2 sessao" in s.detail


def test_logged_in_idle_stays_green():
    assert col.collect_claude([], installed=lambda: True, login=True, active=0).level is Level.GREEN


def test_activity_never_hides_missing_login():
    assert col.collect_claude([], installed=lambda: True, login=False, active=3).level is Level.RED
