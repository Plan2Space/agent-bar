"""Coleta parada, lenta ou com um coletor quebrado: a tela diz a idade do que mostra e nada velho passa por atual.
Dados do cenário de demonstração (sintéticos); nenhum teste lê a máquina nem a rede."""
from __future__ import annotations

import dataclasses
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel

from agent_bar import (
    activity,
    benchmark,
    observability,
    p2s_sessions,
    queues,
    runs,
    session_heartbeats,
)
from agent_bar import collectors as col
from agent_bar import geometry as geo
from agent_bar import settings as cfg
from agent_bar import window as W
from agent_bar.activity import SPINNING, WAITING, Activity
from agent_bar.approvals import ApprovalMemo
from agent_bar.cockpit import health
from agent_bar.core import Worker
from agent_bar.inbox import human_inbox
from agent_bar.models import AgentStatus, Level, PrQueue, PrRow
from agent_bar.p2s_sessions import LockRow, P2SView
from agent_bar.resource_strip import expired
from tests.real_fonts import fonts, real_font  # noqa: F401
from tests.test_agent_bar import gui  # noqa: F401
from tests.test_bar_narrow_live import NOW, _crowd, _flush, _resize_screen, _session, fixed_clock  # noqa: F401

OLLAMA = AgentStatus("Ollama", Level.GRAY, "desligado", "sonda falsa do teste")


@pytest.fixture()
def no_machine(monkeypatch):
    """Nenhuma leitura da máquina real: sem nvidia-smi, sem CPU/discos e sem GET no Ollama."""
    monkeypatch.setattr(col._HOST, "read", lambda: None)
    monkeypatch.setattr(col._GPU, "read", lambda: None)
    monkeypatch.setattr(col, "collect_ollama", lambda _procs: OLLAMA)


def _offline_gh(_args):
    return 1, "offline"


def _boom(*_a, **_k):
    raise RuntimeError("coletor quebrado de propósito")


@pytest.mark.parametrize(("module", "name"), [
    (col, "collect_claude"), (col, "collect_board"), (col, "collect_org_pr_queue"), (col, "collect_github_status"),
    (observability, "collect_observation"), (runs, "collect_runs"), (benchmark, "benchmark_from_env"),
    (p2s_sessions, "collect_p2s"), (col, "collect_ollama"), (col, "collect_codex"), (activity, "claude_activity"),
    (activity, "github_activity"), (activity, "engine_runs"), (col, "local_activity"), (session_heartbeats, "read_heartbeats"),
    (queues, "queue_view"), (col, "_approvals_for"),
])
def test_one_broken_collector_does_not_take_the_snapshot_down(no_machine, monkeypatch, module, name):
    assert hasattr(module, name), name                                           # o teste quebra se o coletor mudar de nome
    monkeypatch.setattr(module, name, _boom)
    snap = col.collect_snapshot(procs_fn=lambda: [], gh=_offline_gh, now=NOW)
    assert snap.claude.name == "Claude" and snap.github.name == "GitHub"


def test_a_broken_collector_says_why_in_its_own_block(no_machine, monkeypatch):
    monkeypatch.setattr(p2s_sessions, "collect_p2s", _boom)
    monkeypatch.setattr(observability, "collect_observation", _boom)
    snap = col.collect_snapshot(procs_fn=lambda: [], gh=_offline_gh, now=NOW)
    assert "coletor sessões falhou: RuntimeError" in snap.p2s.error
    assert snap.observation.source == "indisponível" and "coletor Event Store falhou" in snap.observation.reason
    assert snap.ollama is OLLAMA                                                 # os outros seguiram


def test_a_process_table_that_raises_is_unread_not_empty(no_machine):
    snap = col.collect_snapshot(procs_fn=_boom, gh=_offline_gh, now=NOW)
    assert snap.engines is None


def test_a_github_that_takes_a_minute_does_not_hold_the_local_reading(no_machine):
    release = threading.Event()

    def slow_gh(_args):
        release.wait(30)
        return 1, "offline"

    worker = Worker(cfg.Settings())
    try:
        t0 = time.monotonic()
        snap = col.collect_snapshot(procs_fn=lambda: [], gh=slow_gh, now=NOW, cache=worker._cache, backlog_cache=worker._backlog,
                                    queue_cache=worker._queue, approval_cache=worker._approvals)
        took = time.monotonic() - t0
    finally:
        release.set()
    assert took < 10, took
    assert snap.github.label == "Coletando" and "coletando" in snap.pr_queue.error and "coletando" in snap.board.error


def _stall(bar, monkeypatch, seconds: float) -> None:
    at = bar._read_at
    monkeypatch.setattr(bar, "monotonic", lambda: at + seconds)
    bar._check_stale()


def _live_bar(bar, app, monkeypatch, tmp_path):
    snap = _crowd(monkeypatch, tmp_path, [_session()])
    bar.on_snapshot(snap)
    bar.show()
    _flush(app)
    return snap


def test_a_collection_that_stopped_is_said_on_the_bar_with_its_age(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 10)
    assert not bar.stale_note.isVisibleTo(bar)                                   # alguns ciclos de atraso não são parada
    _stall(bar, monkeypatch, 120)
    assert bar.stale_note.isVisibleTo(bar) and bar.stale_note.text() == "coleta parada há 2 min"
    _stall(bar, monkeypatch, 600)
    assert bar.stale_note.text() == "coleta parada há 10 min"


def test_nothing_on_a_stalled_bar_still_looks_alive(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    chips = list(bar.engine_chips.values())
    assert chips and all(c.dot.text() == "●" for c in chips)
    assert [c.view.state for c in bar.session_chips.values()] == [Activity.RUNNING]
    _stall(bar, monkeypatch, 120)
    frozen = [c.clock.text() for c in chips]
    bar._tick_clocks(NOW.timestamp() + 3600)
    assert [c.clock.text() for c in chips] == frozen                             # cronômetro parado na última leitura
    assert all(c.dot.text() == "○" and "na última leitura" in c.toolTip() for c in chips)
    assert [c.view.state for c in bar.session_chips.values()] == [Activity.STALE]
    assert not bar.run_since
    assert not any(c.isVisibleTo(bar) for c in bar.clocks.values())               # nenhum cronômetro de agente na tela
    assert not set(bar._agent_state.values()) & {*SPINNING, *WAITING}
    assert "vencida" in bar.resources._text and "%" not in bar.resources._text


def test_the_panel_says_the_same_even_when_opened_after_the_stop(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    assert bar.details.stalled_note.text() == "Coleta parada há 2 min: tudo abaixo é a última leitura."
    bar.details.update_snapshot(snap)                                            # reabrir o painel redesenha a mesma leitura
    _flush(app)
    assert bar.details.stalled_note.isVisibleTo(bar.details)
    assert bar.details.resources_panel._last_args[:2] == (None, None)
    shown = " | ".join(lb.text() for card in (bar.details.locks_card, bar.details.queues_card) for lb in card.findChildren(QLabel)
                       if not lb.isHidden())
    assert "ocupad" not in shown and "pendente" not in shown, shown             # lock e fila antigos não ficam como estado de agora


def test_showing_the_same_reading_again_does_not_make_it_new(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    bar.on_snapshot(snap)                                                        # mudar uma preferência reaplica o snapshot
    assert bar.stale_note.isVisibleTo(bar)
    assert all(c.dot.text() == "○" for c in bar.engine_chips.values())
    assert "vencida" in bar.resources._text


def test_a_new_reading_clears_the_warning(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    bar.on_snapshot(_crowd(monkeypatch, tmp_path, [_session()]))
    _flush(app)
    assert not bar.stale_note.isVisibleTo(bar) and not bar.details.stalled_note.isVisibleTo(bar.details)
    assert all(c.dot.text() == "●" for c in bar.engine_chips.values())
    assert [c.view.state for c in bar.session_chips.values()] == [Activity.RUNNING]
    assert "vencida" not in bar.resources._text


def test_a_collection_that_never_answered_is_said_too(gui, monkeypatch):  # noqa: F811
    bar, app, _ = gui
    bar.show()
    _flush(app)
    _stall(bar, monkeypatch, 90)
    assert bar.stale_note.isVisibleTo(bar) and bar.stale_note.text().startswith("coleta parada há")


def test_the_threshold_follows_the_collection_interval(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    bar.settings.local_interval_s = 30
    _stall(bar, monkeypatch, W.STALL_CYCLES * 30 - 1)
    assert not bar.stale_note.isVisibleTo(bar)
    _stall(bar, monkeypatch, W.STALL_CYCLES * 30 + 1)
    assert bar.stale_note.isVisibleTo(bar)


def test_before_github_answers_nothing_claims_that_nothing_needs_you(no_machine):
    release = threading.Event()

    def slow_gh(_args):
        release.wait(30)
        return 1, "offline"

    worker = Worker(cfg.Settings())
    try:
        snap = col.collect_snapshot(procs_fn=lambda: [], gh=slow_gh, now=NOW, cache=worker._cache, backlog_cache=worker._backlog,
                                    queue_cache=worker._queue, approval_cache=worker._approvals)
        assert worker.github_pending()
    finally:
        release.set()
    assert snap.approvals.error and human_inbox(snap.approvals).reason                # indisponível, não "0 pendentes"
    assert snap.github.label == "Coletando"


def test_a_refresh_asked_during_a_read_is_not_lost():
    jobs = []
    cache = col.BackgroundCache(ttl_s=600, spawn=jobs.append, placeholder="nada")
    cache.get("k", lambda: "antes")
    cache.invalidate()                                                           # "Atualizar" com a leitura ainda correndo
    jobs.pop()()
    assert cache.pending
    assert cache.get("k", lambda: "depois") == "antes" and len(jobs) == 1           # relê em seguida
    jobs.pop()()
    assert cache.get("k", lambda: "x") == "depois" and not cache.pending and not jobs


def test_a_broken_codex_collector_is_unknown_not_idle(no_machine, monkeypatch):
    monkeypatch.setattr(col, "collect_codex", _boom)
    snap = col.collect_snapshot(procs_fn=lambda: [], gh=_offline_gh, now=NOW)
    assert snap.activity["Codex"].state is Activity.UNKNOWN


def test_every_other_corner_of_a_stalled_screen_expires_too(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    assert "Coleta parada" in bar.resources.toolTip()
    assert bar.p2s_chip.text() == "Sessões ?" and "coleta parada" in bar.p2s_chip.toolTip()
    seen = []
    monkeypatch.setattr(W, "summary_html", lambda *_a, **kw: seen.append(kw.get("updated")) or "rodapé")
    later = bar._read_wall + 600
    monkeypatch.setattr(bar, "wall", lambda: later)                              # o relógio andou desde a leitura
    bar.details.update_snapshot(snap)
    assert seen and seen[-1].timestamp() == bar._read_wall                          # hora da leitura, não a do redesenho


def test_changing_a_preference_while_stalled_brings_nothing_back(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    for apply in (bar.apply_prefs, bar.details.apply_prefs):
        apply()
        _flush(app)
        assert "vencida" in bar.resources._text and "%" not in bar.resources._text
        assert [c.view.state for c in bar.session_chips.values()] == [Activity.STALE]
        assert bar.details.resources_panel._last_args[:2] == (None, None)


def test_the_session_clocks_of_the_panel_stop_at_the_last_reading(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    session = _session(started=NOW.timestamp() - 600)
    monkeypatch.setattr(W, "views_from_p2s", lambda *_a, **_k: [session])
    bar.on_snapshot(_crowd(monkeypatch, tmp_path, [session]))
    bar.show()
    _flush(app)
    for seconds in (120, 3600):
        _stall(bar, monkeypatch, seconds)
        title = bar.details.sessions_panel.cards["s1"].title.text()
        assert "10:00" in title, (seconds, title)


def _cached_cycle(worker, gh=_offline_gh):
    return col.collect_snapshot(procs_fn=lambda: [], gh=gh, now=NOW, cache=worker._cache, backlog_cache=worker._backlog,
                                queue_cache=worker._queue, approval_cache=worker._approvals)


def _caches(worker):
    return (worker._cache, worker._backlog, worker._queue, worker._approvals)


def test_a_queue_that_failed_does_not_leave_github_being_read_forever(no_machine):
    worker = Worker(cfg.Settings())
    for cache in _caches(worker):
        cache.spawn = lambda fn: fn()
    for _ in range(3):
        snap = _cached_cycle(worker)
    assert snap.pr_queue.error and not worker.github_pending()


def test_approvals_are_read_again_when_the_queue_is(no_machine, monkeypatch):
    head = ["AAA"]
    monkeypatch.setattr(col, "collect_org_pr_queue",
                        lambda *_a, **_k: PrQueue(rows=[PrRow(1, "t", "u", "aguarda", "o/r", head=head[0])], synced=head[0]))
    monkeypatch.setattr(col, "collect_github_status", lambda *_a, **_k: AgentStatus("GitHub", Level.GREEN, "ok", ""))
    monkeypatch.setattr(col, "_approvals_for", lambda queue, *_a, **_k: f"aprovações de {queue.rows[0].head}")
    worker = Worker(cfg.Settings())
    jobs: list = []
    for cache in _caches(worker):
        cache.spawn = jobs.append

    def cycles(n: int):
        for _ in range(n):
            snap = _cached_cycle(worker)
            while jobs:
                jobs.pop(0)()
        return snap

    assert cycles(4).approvals == "aprovações de AAA"
    head[0] = "BBB"                                                              # a mesma PR, com commit novo
    worker.refresh(force=True)
    assert cycles(4).approvals == "aprovações de BBB"


@pytest.mark.parametrize("width", [480, 600, 864])
def test_a_stopped_bar_still_fits_the_monitor(gui, monkeypatch, tmp_path, width):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    _resize_screen(bar, app, monkeypatch, width)
    _stall(bar, monkeypatch, 120)
    _flush(app)
    assert bar.width() <= width, (bar.width(), bar.stale_note.text())
    assert bar.stale_note.isVisibleTo(bar) and "coleta parada há 2 min" in bar.stale_note.toolTip().lower()
    _resize_screen(bar, app, monkeypatch, 3840)
    _stall(bar, monkeypatch, 120)
    assert bar.stale_note.text() == "coleta parada há 2 min"                       # com espaço, o texto inteiro volta


@pytest.mark.parametrize("count", [1, 3])
def test_the_stopped_note_is_the_last_thing_the_width_cut_shortens(real_font, gui, monkeypatch, tmp_path, count):  # noqa: F811
    """O aviso entra no corte, por último: encurta para "⚠" (texto inteiro na dica) e nunca some. Antes disso saem
    todos os itens parados; o espaço que o texto libera volta para o que estava vivo, como em qualquer corte."""
    bar, app, _ = gui
    sessions = [_session(id=f"s{i}", name=f"Sessão {i}") for i in range(count)]
    bar.on_snapshot(_crowd(monkeypatch, tmp_path, sessions))
    bar.show()
    _flush(app)
    _resize_screen(bar, app, monkeypatch, 3840)
    _stall(bar, monkeypatch, 120)
    widths = range(360, 2401, 20)
    short_at: dict[str, set[int]] = {"estreitando": set(), "alargando": set()}
    for way, width in [*(("estreitando", w) for w in reversed(widths)), *(("alargando", w) for w in widths)]:
        _resize_screen(bar, app, monkeypatch, width)
        text = bar.stale_note.text()
        assert bar.stale_note.isVisibleTo(bar), width
        assert bar.width() <= max(width - W.SCREEN_MARGIN, geo.MIN_BAR_W), (width, bar.width(), text)
        assert bar.height() == W.BAR_H, (width, bar.height())
        assert text in ("⚠", "coleta parada há 2 min"), (width, text)
        if text == "⚠":
            short_at[way].add(width)
            idle = {s for s in bar.WIDTH_STEPS[:-1] if s not in (*bar.LIVE_STEPS, "idle_agents")
                    and (s not in bar.SHED_ORDER or bar._hides(s))}
            assert idle <= bar._compact | bar._shed, (width, idle - bar._compact - bar._shed)
    short = short_at["estreitando"]
    assert short and short == short_at["alargando"] == {w for w in widths if w <= max(short)}   # o mesmo limite nos dois sentidos


def test_before_the_first_answer_github_is_being_read_not_failed(no_machine):
    worker = Worker(cfg.Settings())
    jobs: list = []
    for cache in (worker._queue, worker._backlog, worker._approvals):
        cache.spawn = jobs.append                                                  # a fila e o Project ainda não voltaram
    worker._cache.spawn = lambda fn: fn()
    _cached_cycle(worker)
    snap = _cached_cycle(worker)
    assert snap.github.label == "Coletando"                                        # sem a fila e o Project não há o que julgar
    act = snap.activity["GitHub"]
    assert act.state is Activity.UNKNOWN and W.agent_subline(act) == "coletando"
    assert "leitura falhou" not in str(health.github_row(snap))
    for text in (W.board_html(snap.board), W.inbox_html(human_inbox(snap.approvals))):
        assert "coletando" in text and "INDISPONÍVEL" not in text


def test_the_waiting_marker_does_not_turn_the_first_red_into_a_tray_warning(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    shown: list = []
    monkeypatch.setattr(bar, "tray", SimpleNamespace(showMessage=lambda *a: shown.append(a), setToolTip=lambda *_a: None),
                        raising=False)
    bar.settings.notifications = True
    bar._levels.clear()
    red = AgentStatus("GitHub", Level.RED, "Sem acesso", "gh sem login")
    for github in (AgentStatus("GitHub", Level.GRAY, "Coletando", "coletando (primeira leitura)"), red):
        bar.on_snapshot(dataclasses.replace(snap, github=github))
    assert shown == []
    for github in (AgentStatus("GitHub", Level.GREEN, "ok", ""), red):             # uma queda de verdade ainda avisa
        bar.on_snapshot(dataclasses.replace(snap, github=github))
    assert len(shown) == 1


def test_a_queue_that_was_not_read_leaves_approvals_unavailable(no_machine, monkeypatch):
    monkeypatch.setattr(col, "collect_org_pr_queue", lambda *_a, **_k: PrQueue(error="rede fora"))

    def gh(args):
        return (0, '{"login": "alguem"}') if list(args[:2]) == ["api", "user"] else (1, "offline")

    snap = col.collect_snapshot(procs_fn=lambda: [], gh=gh, now=NOW, approval_memo=ApprovalMemo())
    assert snap.approvals.error
    assert human_inbox(snap.approvals).state != "lido"                             # "lido com 0" resolveria os avisos abertos


def test_a_session_reading_that_failed_is_not_an_empty_list(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    monkeypatch.setattr(W, "views_from_p2s", lambda *_a, **_k: [])
    bar.details.update_snapshot(dataclasses.replace(snap, p2s=P2SView(root="", error="pasta ilegível")))
    assert bar.details.sessions_panel.empty.text() == "Sessões sem leitura: pasta ilegível"
    bar.details.update_snapshot(dataclasses.replace(snap, p2s=P2SView(root="")))
    assert bar.details.sessions_panel.empty.text().startswith("Nenhuma sessão ativa")


def test_codex_expires_with_everything_else(no_machine, monkeypatch):
    monkeypatch.setattr(col, "collect_codex", lambda _procs: AgentStatus("Codex", Level.GRAY, "Login nao verificado", ""))
    act = col.collect_snapshot(procs_fn=lambda: [], gh=_offline_gh, now=NOW).activity["Codex"]
    assert act.state is Activity.IDLE and act.aged(act.at + 3600, 30).state is Activity.STALE


def test_the_progress_block_says_it_is_the_last_reading(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    assert bar.workflow.title.text() == f"⚠ {bar._featured.title}"
    assert bar.workflow.step.text() == "coleta parada há 2 min"
    assert "última leitura" in bar.workflow.toolTip()


def test_the_panel_session_that_was_running_is_stale(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    monkeypatch.setattr(W, "views_from_p2s", lambda *_a, **_k: [_session()])
    _live_bar(bar, app, monkeypatch, tmp_path)
    _stall(bar, monkeypatch, 120)
    assert [v.state for v in bar.details.sessions_panel._last[0]] == [Activity.STALE]


def test_a_refresh_says_when_github_is_still_being_read(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    said: list = []
    monkeypatch.setattr(bar, "report", said.append)
    monkeypatch.setattr(bar.worker, "github_pending", lambda: True)
    bar._refresh_pending = True
    bar.on_snapshot(snap)
    assert said and "GitHub ainda sendo lido" in str(said[-1])


def test_every_resource_row_expires_not_only_the_summary(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _live_bar(bar, app, monkeypatch, tmp_path)
    old = expired(bar._strip)
    assert old.rows and {r.value for r in old.rows} == {"vencida"}


def test_a_lock_that_was_held_is_not_shown_as_held_after_the_stop(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    held = P2SView(root="x", locks=[LockRow("sketchup.lock", "alguem", NOW)])
    bar.on_snapshot(dataclasses.replace(snap, p2s=held))

    def locks() -> str:
        _flush(app)
        return " | ".join(lb.text() for lb in bar.details.locks_card.findChildren(QLabel) if not lb.isHidden())

    assert "ocupado" in locks()
    _stall(bar, monkeypatch, 120)
    assert "ocupado" not in locks() and "sem leitura" in locks()


def test_changing_the_panel_timeout_while_stalled_brings_nothing_back(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    monkeypatch.setattr(W, "views_from_p2s", lambda *_a, **_k: [_session()])
    monkeypatch.setattr(W.cfg, "save", lambda _settings: None)
    snap = _live_bar(bar, app, monkeypatch, tmp_path)
    held = P2SView(root="x", locks=[LockRow("sketchup.lock", "alguem", NOW)])
    bar.on_snapshot(dataclasses.replace(snap, p2s=held))
    _stall(bar, monkeypatch, 120)
    bar.set_auto_collapse(30)                                                  # neste caminho só o painel reaplica
    _flush(app)
    assert [v.state for v in bar.details.sessions_panel._last[0]] == [Activity.STALE]
    locks = " | ".join(lb.text() for lb in bar.details.locks_card.findChildren(QLabel) if not lb.isHidden())
    assert "ocupado" not in locks and "sem leitura" in locks, locks
