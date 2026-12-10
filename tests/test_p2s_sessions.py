"""Sessoes P2S na barra flutuante: so leitura dos CHECKPOINT.md e locks. Fixtures sinteticas (repo publico)."""
from __future__ import annotations

import datetime as dt
import os

from agent_bar.models import PrQueue, PrRow
from agent_bar.p2s_sessions import collect_p2s, parse_state, parse_waiting

NOW = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.timezone.utc)


def _touch(p, minutes_ago: int) -> None:
    t = (NOW - dt.timedelta(minutes=minutes_ago)).timestamp()
    os.utime(p, (t, t))


def _tree(tmp_path):
    for name, body, age in (("A", "# CHECKPOINT Sessao A - exemplo\n\nFeito:\n- item\nProximo: aguarda revisao da PR\n", 5),
                            ("B", "# CHECKPOINT Sessao B — DONE (aguarda veredito visual)\n", 120),
                            ("C", "# CHECKPOINT Sessao C\n\n## Bloqueios\nlicenca do dataset (dono)\n", 30)):
        d = tmp_path / "sessions" / name
        d.mkdir(parents=True)
        (d / "CHECKPOINT.md").write_text(body, encoding="utf-8")
        _touch(d / "CHECKPOINT.md", age)
    (tmp_path / "sessions" / "sem-checkpoint").mkdir()
    (tmp_path / "locks").mkdir()
    (tmp_path / "locks" / "gpu.lock").write_text("sessao: D (bench)\ninicio: 2030-01-01T11:20:00+00:00\nETA: 60 min\n", encoding="utf-8")
    return tmp_path


def test_lists_sessions_newest_first_with_state_and_waiting(tmp_path):
    v = collect_p2s(_tree(tmp_path))
    assert v.error is None
    assert [s.name for s in v.sessions] == ["A", "C", "B"]
    a, c, b = v.sessions
    assert a.state == "não declarado" and a.waiting == "Proximo: aguarda revisao da PR"
    assert b.state == "concluída" and b.waiting == "aguarda veredito visual"
    assert c.waiting == "licenca do dataset (dono)"


def test_lock_holder_and_since_come_from_lock_file(tmp_path):
    v = collect_p2s(_tree(tmp_path))
    [lk] = v.locks
    assert lk.name == "gpu.lock" and lk.holder == "D (bench)" and lk.eta == "60 min"
    assert lk.since == dt.datetime(2030, 1, 1, 11, 20, tzinfo=dt.timezone.utc)


def test_missing_root_is_explicit_error_not_empty_list(tmp_path):
    v = collect_p2s(tmp_path / "nao-existe")
    assert v.error and v.sessions == []


def test_no_waiting_declared_returns_none():
    assert parse_waiting("# X\nFeito: tudo\nBloqueios: nenhum\n") is None
    assert parse_waiting("# X\n- nit (não bloqueante)\n") is None
    assert parse_state("# CHECKPOINT X") == "não declarado"


def test_html_shows_sessions_locks_and_prs_by_repo(tmp_path):
    from agent_bar.models import Level
    from agent_bar.window import COLORS, p2s_html

    v = collect_p2s(_tree(tmp_path))
    q = PrQueue(rows=[PrRow(1, "t", "https://github.com/o/r1/pull/1", "pronto", repo="o/r1"),
                      PrRow(2, "t", "https://github.com/o/r1/pull/2", "ci", repo="o/r1"),
                      PrRow(3, "t", "https://github.com/o/r2/pull/3", "ci", repo="o/r2")])
    h = p2s_html(v, q, now=NOW)
    assert f"gpu.lock: <span style='color:{COLORS[Level.YELLOW]}'>D (bench) há 40min" in h
    assert f"sketchup.lock: <span style='color:{COLORS[Level.GREEN]}'>livre" in h
    assert "r1 2 · r2 1" in h
    assert "esperando: aguarda veredito visual" in h and "atualizado há 5min" in h


def test_html_pr_error_is_not_zero():
    from agent_bar.window import p2s_html

    h = p2s_html(None, PrQueue(error="gh offline"))
    assert "não coletado" in h and "indisponível: gh offline" in h


def test_strip_summarizes_sessions_waiting_and_locks_without_opening_panel(tmp_path):
    from agent_bar.window import p2s_strip_text

    text, tip = p2s_strip_text(collect_p2s(_tree(tmp_path)))
    assert text == "Sessões 3 · 2 esperando · gpu: D"          # B esta concluida: nao conta como esperando
    assert "C — não declarado — esperando: licenca do dataset (dono)" in tip and "gpu.lock: D (bench)" in tip


def test_strip_is_explicit_when_source_missing(tmp_path):
    from agent_bar.window import p2s_strip_text

    assert p2s_strip_text(None)[0] == "Sessões ?"
    assert p2s_strip_text(collect_p2s(tmp_path / "x"))[0] == "Sessões ?"


def test_strip_text_stays_short_with_long_holders_and_many_locks(tmp_path):
    from agent_bar.window import p2s_strip_text

    root = _tree(tmp_path)
    (root / "locks" / "gpu.lock").write_text("sessao: " + "X" * 80 + "\n", encoding="utf-8")
    one, _ = p2s_strip_text(collect_p2s(root))
    assert one.endswith("gpu: " + "X" * 12) and len(one) <= 60
    (root / "locks" / "sketchup.lock").write_text("sessao: " + "Y" * 80 + "\n", encoding="utf-8")
    two, tip = p2s_strip_text(collect_p2s(root))
    assert two.endswith("· 2 locks") and "Y" * 80 in tip


def test_strip_without_locks_shows_no_lock_text():
    from agent_bar.p2s_sessions import P2SView
    from agent_bar.window import p2s_strip_text

    text, tip = p2s_strip_text(P2SView(root="r"), engines=[])          # processos lidos, nenhum motor vivo
    assert text == "Sessões 0" and "locks: livres" in tip
