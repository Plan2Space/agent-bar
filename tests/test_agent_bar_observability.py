"""EventStore (agent-runtime) lido em modo somente leitura, fila de PRs da org e as vistas da barra."""
from __future__ import annotations

import sqlite3
import time

import pytest

from agent_bar.observability import collect_observation
from tests.support.event_store import EventStore
from tests.test_agent_bar import gui, snap  # noqa: F401


def fixture_store(tmp_path):
    gov = tmp_path / "governance"
    gov.mkdir()
    path = gov / "event_store.db"
    store = EventStore(path, clock=lambda: 1_800_000_000.0)
    pr_id, _ = store.publish("PR_OPENED", "pr-17", "pr:17", {"pr": 17})
    task_id, _ = store.publish("REVIEW_REQUESTED", "review-17", "pr:17", {"pr": 17}, parent_event_id=pr_id)
    stdout = gov / "review.stdout.log"
    stdout.write_text("review started\nobserved result\n", encoding="utf-8")
    store.run_started(task_id, "codex", ["codex", "review"], gov, 4321, stdout, gov / "missing.stderr.log")
    return gov, path, task_id


def test_read_only_projection_uses_existing_store_and_bounded_log(tmp_path):
    gov, path, task_id = fixture_store(tmp_path)
    before = path.stat().st_mtime_ns
    o = collect_observation(db_path=path, now=1_800_000_010.0)
    assert o.source == "lido" and o.counts["PENDING"] == 1
    assert o.tasks[0].event_id == task_id and o.tasks[0].parent_event_id is not None
    assert o.timeline[0].event_type == "REVIEW_REQUESTED"
    assert o.pipeline[0].job_id == "pr:17"
    assert "observed result" in o.terminal
    assert o.outbox_pending == 0 and o.completed_24h == 0
    assert "indisponíveis" in o.messages_status
    assert path.stat().st_mtime_ns == before


def test_missing_and_incompatible_store_never_create_or_claim_healthy(tmp_path):
    gov = tmp_path / "governance"
    gov.mkdir()
    assert collect_observation(db_path=gov / "event_store.db").source == "indisponível"
    assert not (gov / "event_store.db").exists()
    with sqlite3.connect(gov / "event_store.db") as db:
        db.execute("CREATE TABLE events (id INTEGER)")
    o = collect_observation(db_path=gov / "event_store.db")
    assert o.source == "indisponível" and "incompleto" in o.reason


def test_without_configuration_nothing_is_read_from_any_legacy_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("EVENT_STORE_DB_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "runs" / "governance").mkdir(parents=True)
    o = collect_observation()
    assert o.source == "indisponível" and "não configurado" in o.reason and o.db_path == ""


def test_the_configured_store_comes_from_the_environment(tmp_path, monkeypatch):
    gov, path, _ = fixture_store(tmp_path)
    monkeypatch.setenv("EVENT_STORE_DB_PATH", str(path))
    assert collect_observation().source == "lido"


def test_terminal_path_outside_fixture_root_is_rejected(tmp_path):
    gov, path, task_id = fixture_store(tmp_path)
    outside = tmp_path / "private.log"
    outside.write_text("SECRET OUTSIDE ROOT", encoding="utf-8")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE subprocess_runs SET stdout_path=? WHERE event_id=?", (str(outside), task_id))
    o = collect_observation(db_path=path)
    assert not o.terminal and "SECRET" not in o.terminal_status


def test_terminal_tail_redacts_credentials_before_reaching_the_panel(tmp_path):
    gov, path, task_id = fixture_store(tmp_path)
    token = "ghp_" + "a" * 36
    (gov / "review.stdout.log").write_text(
        f"push with {token}\nAuthorization: Bearer abcdefghijklmnop\napi_key=hunter2hunter2\nok line\n", encoding="utf-8")
    (gov / "missing.stderr.log").write_text(
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\nQUJDREVGR0hJSktM\n-----END RSA PRIVATE KEY-----\nboom\n",
        encoding="utf-8")
    text = "\n".join(collect_observation(db_path=path).terminal)
    assert "ok line" in text and "boom" in text
    for leaked in (token, "abcdefghijklmnop", "hunter2", "MIIEowIBAAKCAQEA", "QUJDREVGR0hJSktM"):
        assert leaked not in text
    assert "<segredo>" in text


def test_terminal_window_cut_inside_a_private_key_hides_the_key_body(tmp_path):
    gov, path, _ = fixture_store(tmp_path)
    body = "\n".join("QUJD" + str(i).zfill(4) * 15 for i in range(200))    # PEM body maior que a janela de 8 KiB
    (gov / "review.stdout.log").write_text(
        f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\nafter key\n", encoding="utf-8")
    text = "\n".join(collect_observation(db_path=path).terminal)
    assert "after key" in text and "QUJD" not in text


def test_store_errors_and_details_are_redacted(tmp_path):
    gov, path, task_id = fixture_store(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET error=? WHERE id=?", ("auth failed token=s3cr3tvalue", task_id))
        db.execute("UPDATE transitions SET detail=?", ("password: pa55word",))
    o = collect_observation(db_path=path)
    assert all("s3cr3tvalue" not in t.error for t in o.tasks)
    assert all("pa55word" not in e.detail for e in o.timeline)


def test_demo_is_explicit_and_cannot_be_mistaken_for_real(tmp_path, monkeypatch):
    gov, path, _ = fixture_store(tmp_path)
    monkeypatch.setenv("AGENT_BAR_DEMO", "1")
    o = collect_observation(db_path=path)
    assert o.source == "demonstração" and o.reason == "Fixture isolada"


def test_expanded_and_full_modes_reuse_the_same_panel(gui):
    bar, app, _ = gui
    bar.show()
    bar.toggle_details()
    assert bar.details.isVisible() and not bar.details.full_mode
    assert not bar.details.operations.isVisible()
    bar.details.mode_button.click()
    assert bar.details.full_mode and bar.details.width() == bar.details.target_width() <= bar.details.FULL_WIDTH   # limitada ao monitor (offscreen = 800 px)
    assert bar.details.operations.isVisible()
    bar.details.mode_button.click()
    assert not bar.details.full_mode and bar.details.width() == bar.details.target_width() <= bar.details.WIDTH
    bar.details.close_panel()
    assert bar.isVisible() and not bar.details.isVisible()


def test_full_view_renders_observed_facts_and_unavailable_channels(gui):
    bar, app, tmp = gui
    gov, path, _ = fixture_store(tmp)
    s = snap(tmp)
    s.observation = collect_observation(db_path=path)
    bar.on_snapshot(s)
    bar.toggle_details()
    bar.details.toggle_full_mode()
    cards = bar.details.operations.cards
    assert "REVIEW_REQUESTED" in cards["timeline"].text()
    assert "pr:17" in cards["pipeline"].text()
    assert "indisponíveis" in cards["messages"].text()
    assert "observed result" in bar.details.operations.terminal.toPlainText()
    assert "LIDO" in bar.details.overview.text() and "REAL" not in bar.details.overview.text()
    assert "lido não comprova produção" in bar.details.overview.text()


# -- fila de PRs da org no painel (a barra so mostra; NUNCA mergeia) --------------------------------------------------------------------------------------
def _pr_node(n, head="a" * 40, review=None, checks="SUCCESS", draft=False, mergeable="MERGEABLE", review_oid=None):
    reviews = [] if review is None else [{"state": review, "commit": {"oid": review_oid or head}}]
    return {"number": n, "title": f"PR {n}", "url": f"https://github.com/Plan2Space/agent-bar/pull/{n}", "isDraft": draft, "mergeable": mergeable, "headRefOid": head,
            "repository": {"nameWithOwner": "Plan2Space/agent-bar"},
            "reviews": {"nodes": reviews}, "commits": {"nodes": [{"commit": {"statusCheckRollup": None if checks is None else {"state": checks}}}]}}


def _prs(nodes, more=False, cursor=None):
    import json
    return json.dumps({"data": {"search": {"pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": nodes}}})


def test_each_open_pr_is_classified_by_what_has_to_happen_next():
    from agent_bar import collectors as col
    nodes = [_pr_node(1, review="APPROVED"),                                              # aprovado no HEAD + CI verde: pronto para o dono mergear
             _pr_node(2, review="CHANGES_REQUESTED"),                                      # achado do revisor no HEAD atual: corrigir
             _pr_node(3, review="CHANGES_REQUESTED", head="b" * 40, review_oid="a" * 40),  # correcao empurrada depois do review: aguarda nova revisao
             _pr_node(4),                                                                  # nunca revisado
             _pr_node(5, draft=True), _pr_node(6, mergeable="CONFLICTING", review="CHANGES_REQUESTED"),
             _pr_node(7, checks="FAILURE", review="APPROVED"),                             # aprovado mas CI vermelho: nunca "pronto"
             _pr_node(8, review="APPROVED", checks="PENDING"),                             # aprovado, CI ainda rodando: aguarda
             _pr_node(9, review="APPROVED", review_oid="c" * 40)]                          # aprovacao de OUTRO commit: nao vale para o HEAD
    q = col.collect_org_pr_queue(lambda a: (0, _prs(nodes)))
    got = {r.number: r.state for r in q.rows}
    assert got == {1: "pronto", 2: "corrigir", 3: "aguarda", 4: "aguarda", 5: "rascunho", 6: "conflito", 7: "ci", 8: "aguarda", 9: "aguarda"}
    assert [r.number for r in q.rows][:2] == [1, 2] and q.error is None                   # o que pede acao vem primeiro
    assert q.counts() == {"pronto": 1, "corrigir": 1, "conflito": 1, "ci": 1, "aguarda": 4, "rascunho": 1}


def test_a_pr_without_any_check_rollup_is_never_ready_to_merge():
    from agent_bar import collectors as col
    q = col.collect_org_pr_queue(lambda a: (0, _prs([_pr_node(1, review="APPROVED", checks=None)])))
    assert q.rows[0].state == "aguarda"                                                    # sem prova de CI nao existe "pronto"


@pytest.mark.parametrize("reply", [(1, "gh: rate limit"), (0, "<html>"), (0, '{"errors":[{"message":"boom"}]}'), (0, '{"data": null}')])
def test_pr_queue_failure_is_an_explicit_error_never_an_empty_list(reply):
    from agent_bar import collectors as col
    q = col.collect_org_pr_queue(lambda a: reply)
    assert q.rows == [] and q.error and q.synced is None


def test_pr_queue_follows_pagination_and_refuses_an_incomplete_count():
    from agent_bar import collectors as col
    pages = [_prs([_pr_node(1)], more=True, cursor="C1"), _prs([_pr_node(2)])]
    assert [r.number for r in col.collect_org_pr_queue(lambda a: (0, pages.pop(0))).rows] == [1, 2]
    forever = col.collect_org_pr_queue(lambda a: (0, _prs([_pr_node(1)], more=True, cursor="C")), max_pages=2)
    assert forever.rows == [] and "incompleta" in forever.error


def test_panel_shows_the_pr_queue_with_links_and_what_needs_the_owner(gui):  # noqa: F811
    from agent_bar import collectors as col
    bar, app, tmp = gui
    s = snap(tmp)
    s.pr_queue = col.collect_org_pr_queue(lambda a: (0, _prs([_pr_node(1, review="APPROVED"), _pr_node(2, review="CHANGES_REQUESTED"), _pr_node(3)])))
    bar.on_snapshot(s)
    text = bar.details.queue.text()
    assert "3 abertos" in text and "1 pronto" in text and "para você mergear" in text and "1 a corrigir" in text
    assert 'href="https://github.com/Plan2Space/agent-bar/pull/1"' in text and "agent-bar#1" in text
    assert bar.details.queue.openExternalLinks() is True


def test_panel_shows_the_queue_error_instead_of_a_zero(gui):  # noqa: F811
    from agent_bar import collectors as col
    bar, app, tmp = gui
    s = snap(tmp)
    s.pr_queue = col.collect_org_pr_queue(lambda a: (1, "gh: rate limit"))
    bar.on_snapshot(s)
    assert "indisponível" in bar.details.queue.text() and "rate limit" in bar.details.queue.text() and "0 abertos" not in bar.details.queue.text()


# -- icones: bolinha colorida quando conectado/desconectado; logo animado do proprio agente quando trabalhando ------------------------------------------------------
def _snap_with(tmp, **levels):
    from agent_bar.models import AgentStatus, Level
    s = snap(tmp)
    for name, (level, label) in levels.items():
        setattr(s, name, AgentStatus({"github": "GitHub"}.get(name, name.capitalize()), level, label, "detalhe"))
    return s


def test_logo_spins_only_with_proven_activity_not_with_connection_color(gui):  # noqa: F811
    """ACTIVITY-INDICATORS-001: conexao (selo) e atividade (anel) separadas; so atividade comprovada gira."""
    from dataclasses import replace

    from agent_bar.activity import Activity, AgentActivity
    from agent_bar.models import Level
    bar, app, tmp = gui
    s = _snap_with(tmp, claude=(Level.GREEN, "Conectado"), github=(Level.GREEN, "Conectado"))
    now = time.time()
    s.activity = {"Claude": AgentActivity(Activity.RUNNING, running=2, at=now), "GitHub": AgentActivity(Activity.IDLE, at=now)}
    bar.on_snapshot(s)
    assert bar.icons["Claude"].working is True and bar.icons["Claude"].level is Level.GREEN
    assert bar.icons["GitHub"].working is False and bar.anim_timer.isActive()
    assert bar.labels["Claude"].text() == "Claude 2" and bar.sublabels["Claude"].text() == "ativos"   # contagem ao lado do nome
    assert bar.sublabels["GitHub"].text() == "ocioso"
    bar.on_snapshot(replace(s, activity={"Claude": AgentActivity(Activity.IDLE, at=now), "GitHub": AgentActivity(Activity.IDLE, at=now)}))
    assert not any(i.working for i in bar.icons.values()) and not bar.anim_timer.isActive()   # ninguem trabalhando: sem animacao
    bar.on_snapshot(replace(s, activity={"Claude": AgentActivity(Activity.RUNNING, running=1, at=now - 999)}))
    assert bar.icons["Claude"].activity is Activity.STALE and not bar.icons["Claude"].working   # leitura velha nao gira
    assert bar.icons["GitHub"].activity is Activity.UNKNOWN                                  # sem leitura: desconhecido


def test_each_agent_has_its_own_logo_painter_and_the_animation_advances(gui):  # noqa: F811
    from agent_bar import window as w
    from agent_bar.activity import Activity, AgentActivity
    from agent_bar.models import Level
    bar, app, tmp = gui
    assert set(w.LOGO_PAINTERS) == {"Claude", "GitHub", "Ollama", "Codex"}
    icon = bar.icons["Claude"]
    icon.set_state(Level.GREEN, Activity.RUNNING)
    before = icon.phase
    bar._tick_animation()
    assert icon.phase != before
    for name, ic in bar.icons.items():                                                     # os desenhos nao quebram em nenhum estado
        for act in Activity:
            ic.set_state(Level.GREEN, act)
            assert not ic.grab().isNull(), (name, act)


def test_the_panel_explains_the_colors_and_marks_working_agents_with_a_glyph(gui):  # noqa: F811
    from agent_bar.models import Level
    bar, app, tmp = gui
    bar.on_snapshot(_snap_with(tmp, claude=(Level.BLUE, "Trabalhando")))
    legend = bar.details.legend.text().lower()
    assert "conectado" in legend and "desconectado" in legend and "logo animado" in legend and "trabalhando" in legend
    assert "&#10043;" in bar.details.agents.text()                                         # glifo de trabalho no lugar da bolinha azul


def test_pr_links_are_rendered_only_for_github_urls():
    from agent_bar import window as w
    from agent_bar.models import PrQueue, PrRow
    q = PrQueue(rows=[PrRow(1, "ok", "https://github.com/o/r/pull/1", "corrigir"), PrRow(2, "mau", "javascript:alert(1)", "corrigir"),
                      PrRow(3, "file", "file:///C:/Windows/System32/calc.exe", "ci")], synced="2026-11-04T12:00:00Z")
    html = w.queue_html(q)
    assert 'href="https://github.com/o/r/pull/1"' in html
    assert "javascript:" not in html and "file:///" not in html                              # nunca vira link clicavel
    assert "#2" in html and "#3" in html                                                     # mas o PR continua listado, como texto


def test_timer_shows_under_spinning_logo_and_engine_chips_follow_processes(gui):  # noqa: F811
    from agent_bar.activity import Activity, AgentActivity, EngineRun
    from agent_bar.models import Level
    bar, app, tmp = gui
    s = _snap_with(tmp, claude=(Level.GREEN, "Conectado"), github=(Level.GREEN, "Conectado"))
    now = time.time()
    s.activity = {"Claude": AgentActivity(Activity.RUNNING, running=1, at=now), "GitHub": AgentActivity(Activity.IDLE, at=now)}
    s.engines = [EngineRun("vray", "V-Ray", 7, now - 187)]
    bar.on_snapshot(s)
    bar._tick_clocks(now + 65)
    assert not bar.clocks["Claude"].isHidden() and bar.clocks["GitHub"].isHidden()
    assert bar.engine_chips["vray"].clock.text() == "V-Ray 4:12" and bar.clock_timer.isActive()
    s.activity = {"Claude": AgentActivity(Activity.IDLE, at=now)}
    s.engines = []
    bar.on_snapshot(s)
    assert bar.clocks["Claude"].isHidden() and not bar.engine_chips and not bar.clock_timer.isActive()


def test_minimized_bar_shows_no_timers_engine_chips_or_sessions(gui, monkeypatch):  # noqa: F811
    from agent_bar.activity import Activity, AgentActivity, EngineRun
    from agent_bar.models import Level
    bar, app, tmp = gui
    monkeypatch.setenv("AGENT_BAR_SETTINGS", str(tmp / "settings.json"))          # toggle_minimized grava: nunca no arquivo real
    s = _snap_with(tmp, claude=(Level.GREEN, "Conectado"))
    now = time.time()
    s.activity = {"Claude": AgentActivity(Activity.RUNNING, running=1, at=now)}
    s.engines = [EngineRun(k, k, i, now) for i, k in enumerate(("sketchup", "vray", "blender", "ollama", "tests"))]
    bar.settings.minimized = False
    bar.on_snapshot(s)
    assert [c.isHidden() for c in bar.engine_chips.values()] == [False, False, True, True, True]
    assert bar.engines_more.text() == "+3" and "tests" in bar.engines_more.toolTip()
    bar.toggle_minimized()
    bar._tick_clocks()
    try:
        assert bar.clocks["Claude"].isHidden() and bar.p2s_chip.isHidden() and bar.engines_more.isHidden()
        assert all(c.isHidden() for c in bar.engine_chips.values())
    finally:
        bar.toggle_minimized()


def test_engine_chip_is_recognisable_on_its_own(gui):  # noqa: F811
    from agent_bar import window as w
    from agent_bar.activity import EngineRun
    bar, app, tmp = gui
    assert w.chip_text(EngineRun("tests", "Testes (pytest)", 1, None), "3:12") == "Testes 3:12"
    assert w.chip_text(EngineRun("sketchup", "SketchUp ×2", 1, None), "1:05") == "SketchUp ×2 1:05"
    long = w.chip_text(EngineRun("x", "Um programa de nome enorme", 1, None), "1:02:33")
    assert len(long) <= w.CHIP_LABEL_MAX and long.endswith("… 1:02:33")      # o tempo nunca e cortado
    tests_run = EngineRun("tests", "Testes (pytest)", 1, None, exe=r"C:\Python\python.exe")
    assert w.engine_pixmap(tests_run).toImage() == w._mono_pixmap(tests_run, 18).toImage()   # nunca o icone do Python
    chip = w.EngineChip(EngineRun("vray", "V-Ray", 9, 100.0, exe=r"C:\x\vray.exe"))
    chip.tick(100.0 + 187)
    assert chip.clock.text() == "V-Ray 3:07" and "V-Ray — rodando há 3:07 — pid 9" in chip.toolTip()


# -- MC-02a: chips das sessoes P2S na barra (fonte = checkpoint, nunca gira) --------------------------------------
def _p2s(*rows):
    import datetime as dt

    from agent_bar.p2s_sessions import P2SView, SessionRow
    now = dt.datetime.now(dt.timezone.utc)
    return P2SView(root="x", sessions=[SessionRow(n, t, st, now - dt.timedelta(seconds=age), wait)
                                       for n, t, st, age, wait in rows])


def test_checkpoint_sessions_map_honestly_and_never_claim_to_run():
    from agent_bar import session_views as sv
    from agent_bar.activity import Activity, AgentActivity
    view = _p2s(("P2S-S1-A-RENDER", "RENDER (EM CURSO)", "em curso", 60, None),
                ("P2S-S1-B-GATES", "GATES aguardando revisão", "aguardando", 120, "aguardando revisão"),
                ("P2S-S1-C-FEITA", "FEITA DONE", "concluída", 10, None),
                ("P2S-S1-D-ANTIGA", "ANTIGA", "em curso", 3 * 86400, None))
    rows, extra = sv.bar_sessions(view)
    assert [r.name for r in rows] == ["RENDER", "GATES"] and extra == 0           # concluida e antiga fora
    assert rows[0].state is Activity.UNKNOWN and rows[0].source == "checkpoint"   # "em curso" declarado != executando
    assert rows[1].state is Activity.WAITING_DEPENDENCY and rows[1].waiting_reason == "aguardando revisão"
    assert all(r.started is None for r in rows)                                    # sem inicio no checkpoint: sem cronometro


def test_more_than_the_strip_holds_becomes_a_counter():
    from agent_bar import session_views as sv
    view = _p2s(*[(f"P2S-S{i}", "T", "em curso", 10 + i, None) for i in range(5)])
    rows, extra = sv.bar_sessions(view)
    assert len(rows) == sv.CHIP_MAX and extra == 2
    assert sv.bar_sessions(None) == ([], 0)
    assert sv.bar_sessions(type(view)(root="x", error="sem pasta")) == ([], 0)


def test_bar_shows_one_chip_per_active_session_and_grows_without_cutting(gui, monkeypatch):  # noqa: F811
    from agent_bar import geometry as geo
    from agent_bar import window as W
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 4000, 1200)])          # monitor largo: o teto nao interfere
    bar, app, tmp = gui
    s = snap(tmp)
    base = bar.width()
    s.p2s = _p2s(("P2S-S1-A-RENDER", "RENDER", "em curso", 60, None), ("P2S-S1-B-GATES", "G", "aguardando", 5, "aguardando X"))
    bar.on_snapshot(s)
    assert set(bar.session_chips) == {"P2S-S1-A-RENDER", "P2S-S1-B-GATES"}
    area = geo.pick_screen(W.screen_bounds(), bar.x(), bar.y(), bar.width(), bar.height())
    assert bar.width() == max(W.BAR_W, min(bar.layout().sizeHint().width(), area.width - W.SCREEN_MARGIN))   # segue o conteudo
    assert bar.width() >= base and bar.width() <= max(W.BAR_W, area.width - W.SCREEN_MARGIN)             # nunca passa do monitor
    with_chips = bar.width()
    chip = bar.session_chips["P2S-S1-B-GATES"]
    assert "checkpoint" in chip.toolTip() and "aguardando X" in chip.toolTip()
    s.p2s = _p2s(("P2S-S1-B-GATES", "G", "concluída", 5, None))
    bar.on_snapshot(s)
    assert bar.session_chips == {}
    assert bar.width() == max(W.BAR_W, min(bar.layout().sizeHint().width(), area.width - W.SCREEN_MARGIN))
    assert bar.width() < with_chips                                                        # sem os chips a faixa encolhe


def test_session_chip_click_opens_the_panel_and_minimized_hides_chips(gui):  # noqa: F811
    bar, app, tmp = gui
    s = snap(tmp)
    s.p2s = _p2s(("P2S-S1-A-RENDER", "RENDER", "em curso", 60, None))
    bar.on_snapshot(s)
    chip = next(iter(bar.session_chips.values()))
    chip.on_click(chip.view.id)
    assert bar.details.isVisible()
    bar.details.close_panel()
    bar.toggle_minimized()
    assert not chip.isVisible() and (bar.width(), bar.height()) == (44, 44)
    bar.toggle_minimized()
    from agent_bar.window import BAR_H
    assert bar.height() == max(BAR_H, bar.layout().minimumSize().height()) and bar.width() >= 640


def test_resource_strip_shows_measured_values_and_hides_when_minimized(gui):  # noqa: F811
    from agent_bar import host_telemetry as H
    bar, app, tmp = gui
    s = snap(tmp)
    s.host = H.HostSample(taken_s=1.0, cores=8, cpu_pct=30.0, ram_used_mib=4096.0, ram_total_mib=8192.0)
    s.gpu = None
    bar.on_snapshot(s)
    assert bar.resources.text() == "CPU 30% · GPU — · RAM 4,0/8,0 GB · Locks —" and not bar.resources.isHidden()
    bar.toggle_minimized()
    assert bar.resources.isHidden()
    bar.toggle_minimized()
    assert not bar.resources.isHidden()
    s.host = None
    bar.on_snapshot(s)
    assert bar.resources.isHidden()


def test_panel_groups_session_cards_and_shows_resource_meters(gui):  # noqa: F811
    from agent_bar import host_telemetry as H
    bar, app, tmp = gui
    s = snap(tmp)
    s.p2s = _p2s(("P2S-S1-A-RENDER", "RENDER", "em curso", 60, None), ("P2S-S1-B-GATES", "GATES", "aguardando", 60, "revisão"))
    s.host = H.HostSample(taken_s=1.0, cpu_pct=30.0, ram_used_mib=1024.0, ram_total_mib=4096.0)
    bar.on_snapshot(s)
    sp = bar.details.sessions_panel
    assert set(sp.cards) == {"P2S-S1-A-RENDER", "P2S-S1-B-GATES"}
    assert sp.headers["need"].text() == "Precisa de atenção (1)" and sp.headers["unk"].text() == "Sem confirmação (1)"
    assert bar.details.resources_panel.meters["cpu"].model.text == "30%"


def test_bar_shows_a_heartbeat_only_session_with_its_real_state(gui):  # noqa: F811
    import datetime as dt
    bar, app, tmp = gui
    s = snap(tmp)
    s.p2s = None
    now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    s.heartbeats = {"P2S-S9-X-LIVE": {"schema": "session_heartbeat/1.0", "session_id": "P2S-S9-X-LIVE", "ts": now,
                                      "activity_state": "RUNNING", "current_task": "render"}}
    bar.on_snapshot(s)
    chip = bar.session_chips["P2S-S9-X-LIVE"]
    assert chip.view.source == "heartbeat" and chip.view.state.name == "RUNNING"
    assert set(bar.details.sessions_panel.cards) == {"P2S-S9-X-LIVE"}


def test_modes_hide_groups_lock_blocks_drag_and_timers_off_removes_times(gui):  # noqa: F811
    from agent_bar import host_telemetry as H
    bar, app, tmp = gui
    s = snap(tmp)
    s.host = H.HostSample(taken_s=1.0, cpu_pct=30.0, ram_used_mib=1024.0, ram_total_mib=4096.0)
    s.p2s = _p2s(("P2S-S1-A-RENDER", "RENDER", "aguardando", 60, "revisão"))
    bar.on_snapshot(s)
    assert not bar.resources.isHidden() and not bar.pr.isHidden()
    bar.set_mode("compact")
    assert bar.resources.isHidden() and bar.pr.isHidden() and not bar.p2s_chip.isHidden() and bar.settings.bar_mode == "compact"
    bar.set_show("resources", True)
    assert bar.settings.bar_mode == "custom" and not bar.resources.isHidden() and bar.pr.isHidden()
    bar.set_show("agents", False)
    assert all(i.isHidden() for i in bar.icons.values())
    bar.set_show("sessions", False)
    assert all(c.isHidden() for c in bar.session_chips.values()) and bar.p2s_chip.isHidden()
    bar.set_icon_px(36)
    assert all(i.width() == 36 for i in bar.icons.values())
    bar.set_locked(True)
    assert bar._prefs().locked and bar.settings.locked
    bar.set_mode("full")
    bar.details.apply_prefs()
    assert bar.details.sessions_panel.show_done is True


def test_locked_bar_does_not_move_but_still_opens_the_panel(gui):  # noqa: F811
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    bar, app, tmp = gui
    bar.set_locked(True)
    start = bar.pos()
    g = QPointF(bar.mapToGlobal(bar.rect().center()))
    mk = lambda t, off, btns: QMouseEvent(t, QPointF(10, 10), g + QPointF(off, off), Qt.MouseButton.LeftButton,  # noqa: E731
                                          btns, Qt.KeyboardModifier.NoModifier)
    bar.mousePressEvent(mk(QEvent.Type.MouseButtonPress, 0, Qt.MouseButton.LeftButton))
    bar.mouseMoveEvent(mk(QEvent.Type.MouseMove, 80, Qt.MouseButton.LeftButton))
    assert bar.pos() == start and bar._moved is False
    bar.mouseReleaseEvent(mk(QEvent.Type.MouseButtonRelease, 80, Qt.MouseButton.NoButton))
    assert bar.details.isVisible()                                              # clique (sem arrasto) abriu o painel
    bar.details.close_panel()
    bar.set_locked(False)
    bar.mousePressEvent(mk(QEvent.Type.MouseButtonPress, 0, Qt.MouseButton.LeftButton))
    bar.mouseMoveEvent(mk(QEvent.Type.MouseMove, 40, Qt.MouseButton.LeftButton))
    assert bar._moved is True


def test_locked_panel_titlebar_does_not_drag(gui):  # noqa: F811
    from PySide6.QtCore import QPoint
    bar, app, tmp = gui
    bar.details.open_panel()
    bar.set_locked(True)
    tb, before = bar.details.titlebar, bar.details.pos()
    tb._off = QPoint(5, 5)
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    ev = QMouseEvent(QEvent.Type.MouseMove, QPointF(5, 5), QPointF(before.x() + 300, before.y() + 300),
                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    tb.mouseMoveEvent(ev)
    assert bar.details.pos() == before and bar.details.user_moved is False


def test_panel_auto_collapses_after_idle_seconds(gui, monkeypatch):  # noqa: F811
    bar, app, tmp = gui
    bar.set_auto_collapse(30)
    bar.details.open_panel()
    assert bar.details.idle_timer.isActive()
    monkeypatch.setattr(type(bar.details), "underMouse", lambda self: True)
    monkeypatch.setattr(type(bar.details), "isActiveWindow", lambda self: False)
    bar.details._last_use = 0.0
    bar.details._auto_collapse(now=1000.0)                                      # em uso (mouse em cima): nao fecha e renova o uso
    assert bar.details.isVisible() and bar.details._last_use == 1000.0
    monkeypatch.setattr(type(bar.details), "underMouse", lambda self: False)
    bar.details._auto_collapse(now=1010.0)                                      # 10 s < 30 s: ainda aberto
    assert bar.details.isVisible()
    bar.details._auto_collapse(now=1031.0)                                      # 31 s sem uso: fecha e para o timer
    assert not bar.details.isVisible() and not bar.details.idle_timer.isActive()


def test_custom_mode_seeds_from_the_current_mode_and_bad_numbers_keep_the_rest(tmp_path):
    from agent_bar import layout_prefs as lp
    from agent_bar import settings as cfg
    s = cfg.Settings(bar_mode="compact")
    lp.set_mode(s, "custom", seed=True)
    assert lp.effective(s).show["resources"] is False and s.bar_mode == "custom"
    p = tmp_path / "s.json"
    p.write_text('{"x": 7, "icon_px": "big", "auto_collapse_s": null, "locked": true}', encoding="utf-8")
    got = cfg.load(p)
    assert got.x == 7 and got.locked is True and got.icon_px == 0 and got.auto_collapse_s == 0


def test_panel_p2s_text_follows_each_flag_independently(gui):  # noqa: F811
    from agent_bar import window as W
    bar, app, tmp = gui
    view = _p2s(("P2S-S1-A-RENDER", "RENDER", "aguardando", 60, "revisão"))
    full = W.p2s_html(view, None)
    assert "Sessões P2S" in full and "Locks" in full
    no_locks = W.p2s_html(view, None, locks=False)
    assert "Sessões P2S" in no_locks and "Locks" not in no_locks
    no_sessions = W.p2s_html(view, None, sessions=False)
    assert "Sessões P2S" not in no_sessions and "Locks" in no_sessions and "P2S-S1-A-RENDER" not in no_sessions
    assert "atualizado há" in full and "atualizado há" not in W.p2s_html(view, None, timers=False)
    assert W.p2s_html(view, None, sessions=False, locks=False) == ""
    s = snap(tmp)
    s.p2s = view
    bar.on_snapshot(s)
    bar.set_show("locks", False)
    assert "Locks" not in bar.details.p2s.text() and "Sessões P2S" not in bar.details.p2s.text()   # sessoes = cards; texto so de locks



def _mouse(kind, local_x, global_x, buttons):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    t = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease,
         "dbl": QEvent.Type.MouseButtonDblClick}[kind]
    return QMouseEvent(t, QPointF(local_x, 20), QPointF(global_x, 300), Qt.MouseButton.LeftButton, buttons,
                       Qt.KeyboardModifier.NoModifier)


def test_dragging_the_right_edge_sets_the_width_and_double_click_resets_it(gui):  # noqa: F811
    from PySide6.QtCore import Qt
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    left, w0 = bar.x(), bar.width()
    L = Qt.MouseButton.LeftButton
    bar.mousePressEvent(_mouse("press", w0 - 2, left + w0 - 2, L))
    bar.mouseMoveEvent(_mouse("move", w0 - 100, left + w0 - 100, L))
    assert bar.settings.bar_w == bar.width() and bar.width() != w0 and bar.x() == left
    bar.mouseReleaseEvent(_mouse("release", w0 - 100, left + w0 - 100, Qt.MouseButton.NoButton))
    assert bar._resize is None and not bar.details.isVisible()                  # arrastar a borda nao abre o painel
    bar.mouseDoubleClickEvent(_mouse("dbl", bar.width() - 2, 0, L))
    assert bar.settings.bar_w == 0


def _sheds(bar, width: int, group: str) -> bool:
    """Ajusta a barra a uma largura manual e diz se ela abriu mão de `group` ali."""
    bar.settings.bar_w = width
    bar._fit_width()
    return group in bar._shed


def test_locked_or_minimized_bar_has_no_resize_edge_and_narrow_width_sheds_low_priority_groups(screen_font, gui):  # noqa: F811
    """A largura em que um grupo sai da barra depende da fonte (em Arial os recursos saem em 418 px; sem fonte nenhuma,
    com cada glifo virando caixa, saíam bem antes): por isso ela é MEDIDA, numa fonte de tela de verdade. Os recursos
    saem na primeira largura em que não cabem mais, depois dos grupos de menor prioridade, e nem um pixel antes."""
    from agent_bar import geometry as geo
    from agent_bar import host_telemetry as H
    bar, app, tmp = gui
    s = snap(tmp)
    s.host = H.HostSample(taken_s=1.0, cpu_pct=30.0, ram_used_mib=1024.0, ram_total_mib=4096.0)
    bar.on_snapshot(s)
    assert bar._edge_at(0) == "left"
    bar.set_locked(True)
    assert bar._edge_at(0) is None
    bar.set_locked(False)
    narrow = next((w for w in range(bar.width(), geo.MIN_BAR_W - 1, -1) if _sheds(bar, w, "resources")), None)
    assert narrow is not None, "nenhuma largura até a mínima faz a barra abrir mão dos recursos"
    assert "resources" in bar._shed and bar.resources.isHidden()
    assert {"prs", "strip"} <= bar._shed                                           # os de menor prioridade saíram antes
    assert bar.width() == max(narrow, bar.layout().sizeHint().width())             # nada cortado: omite grupos e, esgotados, cresce
    assert bar.shed_more.text().startswith("+") and "recursos" in bar.shed_more.toolTip()    # o que sumiu e avisado
    assert not _sheds(bar, narrow + 1, "resources") and not bar.resources.isHidden()
    assert bar.layout().sizeHint().width() == narrow + 1 == bar.width()            # com eles a barra pede 1 px a mais: saíram só quando não couberam
    bar.settings.bar_w = 0
    bar._fit_width()
    assert bar._shed == set() and not bar.resources.isHidden()
    bar.toggle_minimized()
    assert bar._edge_at(0) is None


def test_bar_remembers_width_per_monitor_and_adopts_it(gui, monkeypatch):  # noqa: F811
    bar, app, tmp = gui
    monkeypatch.setattr(type(bar), "_screen_key", lambda self: "A@100x100")
    bar.settings.bar_w = 700
    bar._save_screen_layout()
    assert bar.settings.screen_layouts["A@100x100"]["w"] == 700
    monkeypatch.setattr(type(bar), "_screen_key", lambda self: "B@200x200")
    bar.settings.screen_layouts["B@200x200"] = {"x": 0, "y": 0, "w": 520}
    bar._adopt_screen_layout()
    assert bar.settings.bar_w == 520


def test_double_click_on_edge_does_not_toggle_panel_and_layout_cap_is_lru(gui, monkeypatch):  # noqa: F811
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    from PySide6.QtCore import Qt
    L, N = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    shown = bar.details.isVisible()
    bar.mousePressEvent(_mouse("press", 1, bar.x() + 1, L))
    bar.mouseReleaseEvent(_mouse("release", 1, bar.x() + 1, N))
    bar.mouseDoubleClickEvent(_mouse("dbl", 1, bar.x() + 1, L))
    bar.mouseReleaseEvent(_mouse("release", 1, bar.x() + 1, N))
    assert bar.details.isVisible() == shown and bar.settings.bar_w == 0
    monkeypatch.setattr(type(bar), "_screen_key", lambda self: "KNEW")
    bar.settings.screen_layouts = {f"K{i}": {"x": 0, "y": 0, "w": 400} for i in range(16)}
    bar._save_screen_layout()
    assert "KNEW" in bar.settings.screen_layouts and "K0" not in bar.settings.screen_layouts


def test_startup_restores_position_and_width_saved_for_the_monitor(gui, monkeypatch):  # noqa: F811
    bar, app, tmp = gui
    monkeypatch.setattr(type(bar), "_screen_key", lambda self: "M@1x1")
    bar.settings.screen_layouts = {"M@1x1": {"x": 60, "y": 30, "w": 700}}
    bar.settings.bar_w = 0
    bar._restore_screen_layout()
    assert bar.settings.bar_w == 700 and bar.width() >= 320
    monkeypatch.setattr(type(bar), "_screen_key", lambda self: "OTHER@1x1")
    bar.settings.bar_w = 555
    bar._restore_screen_layout()
    assert bar.settings.bar_w == 555                                              # monitor sem layout guardado: nada muda


def test_bar_labels_keep_light_text_when_a_light_theme_is_applied(gui):  # noqa: F811
    """Regressao 2026-12-06 (captura real): com o tema claro a ponte do tema pintava o texto da barra de marrom sobre o fundo escuro."""
    from agent_bar.cockpit.ui.theme import catalog as C
    from agent_bar.cockpit.ui.theme import qt as Q
    bar, app, tmp = gui
    bar.show()
    before = bar.pr.styleSheet()
    store = {"key": C.DEFAULT}
    mgr = Q.ThemeManager(load_key=lambda: store["key"], save_key=lambda k: store.update(key=k), app=app)   # gerenciador proprio: nao toca o global
    old = (app.palette(), app.styleSheet(), app.font())
    try:
        mgr.apply(C.get("github-light"))
        app.processEvents()
        assert bar.pr.styleSheet() == before and "bdbdc4" in bar.pr.styleSheet().lower()
        assert bar.palette().windowText().color().lightness() > 200                   # texto claro mesmo com paleta do app clara
    finally:
        mgr.apply(C.get(C.DEFAULT))
        mgr.close()
        app.setPalette(old[0])
        app.setStyleSheet(old[1])
        app.setFont(old[2])
        app.processEvents()


def _lum(c) -> float:
    def ch(v: int) -> float:
        x = v / 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def _contrast(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_every_bar_label_is_readable_in_every_theme_and_mode(gui):  # noqa: F811
    """Contraste >= 4,5:1 do texto de cada rotulo da barra contra o fundo, em todos os temas e modos (regressao do marrom sobre escuro)."""
    import re

    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QLabel

    from agent_bar import host_telemetry as H
    from agent_bar.cockpit.ui.mission import SessionChip
    from agent_bar.cockpit.ui.theme import catalog as C
    from agent_bar.cockpit.ui.theme import qt as Q
    bar, app, tmp = gui
    s = snap(tmp)
    s.host = H.HostSample(taken_s=1.0, cpu_pct=30.0, ram_used_mib=1024.0, ram_total_mib=4096.0)
    from agent_bar.activity import EngineRun
    s.engines = [EngineRun("vray", "V-Ray", 7, time.time() - 187)]                    # chip do motor: texto direto sobre a barra escura
    from agent_bar import window as _W
    from agent_bar.bar_widgets import Featured
    _orig = _W.featured_workflow
    _W.featured_workflow = lambda *a: Featured("Render 5/8", "câmera frente", 0.625, "")  # o texto do progresso também é medido
    bar.on_snapshot(s)
    _W.featured_workflow = _orig
    bar._tick_clocks(time.time())
    bar.show()
    assert bar.engine_chips, "o teste precisa ter um chip do motor para checar"
    # fundo da barra: QColor(20, 20, 24, 225) sobre o PIOR caso (area de trabalho branca) = a cor mais clara que o texto enfrentaria
    a = 225 / 255
    bg = QColor(round(20 * a + 255 * (1 - a)), round(20 * a + 255 * (1 - a)), round(24 * a + 255 * (1 - a)))
    store = {"key": C.DEFAULT}
    mgr = Q.ThemeManager(load_key=lambda: store["key"], save_key=lambda k: store.update(key=k), app=app)
    old = (app.palette(), app.styleSheet(), app.font())
    bad: list[str] = []
    checked = 0
    try:
        for theme in C.THEMES:
            mgr.apply(theme)
            for mode in ("compact", "normal", "full", "custom"):
                bar.set_mode(mode)
                app.processEvents()
                for lb in bar.findChildren(QLabel):
                    if not lb.isVisibleTo(bar) or not lb.text():
                        continue
                    p = lb.parent()
                    inside_chip = False
                    while p is not None and p is not bar:
                        inside_chip = inside_chip or isinstance(p, SessionChip) or type(p).__name__ == "StatusIcon"
                        p = p.parent()
                    if inside_chip:                                                  # SessionChip pinta fundo proprio; o chip do motor fica direto sobre a barra e É checado
                        continue
                    m = re.search(r"(?<![-\w])color\s*:\s*([^;]+)", lb.styleSheet())
                    rgb = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", m.group(1).strip()) if m else None
                    color = QColor(*map(int, rgb.groups())) if rgb else QColor(m.group(1).strip()) if m else lb.palette().windowText().color()
                    if not color.isValid():
                        bad.append(f"{theme.key}/{mode}: cor invalida em {lb.text()[:20]!r}")
                        continue
                    checked += 1
                    if _contrast(color, bg) < 4.5:
                        bad.append(f"{theme.key}/{mode}: {lb.text()[:24]!r} {color.name()} sobre fundo = {_contrast(color, bg):.1f}:1")
    finally:
        mgr.apply(C.get(C.DEFAULT))
        mgr.close()
        app.setPalette(old[0])
        app.setStyleSheet(old[1])
        app.setFont(old[2])
        app.processEvents()
    assert checked > 20, "o teste precisa ter olhado rotulos de verdade"
    assert not bad, "\n".join(bad[:12])


def _chip_probe(chip) -> tuple:
    img = chip.grab().toImage()
    h = img.height() // 2
    return tuple(img.pixelColor(x, y).name() for x, y in ((img.width() - 4, h), (img.width() // 2, 3), (img.width() // 2, img.height() - 4)))


def test_bar_session_chips_are_dark_with_readable_text_in_every_theme(gui, monkeypatch):  # noqa: F811
    """REFERENCE-UI: chip escuro (letra, nome curto, tempo, cor do estado so como acento), igual em qualquer tema."""
    from PySide6.QtGui import QColor

    from agent_bar import geometry as geo
    from agent_bar import window as W
    from agent_bar.cockpit.ui import mission as M
    from agent_bar.cockpit.ui.theme import catalog as C
    from agent_bar.cockpit.ui.theme import qt as Q
    for role in M.BAR_CHIP_ACCENT:                                                       # texto sobre a superficie e acento sobre a barra
        surface, text, accent = M.bar_chip_colors(role)
        assert _contrast(text, surface) >= 4.5, role
        assert _contrast(accent, QColor(48, 48, 52)) >= 3.0, role                          # contorno/badge (nao-texto): 3:1; fundo = pior caso (barra sobre branco)
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 4000, 1200)])
    bar, app, tmp = gui
    s = snap(tmp)
    s.p2s = _p2s(("P2S-S1-A-RENDER", "RENDER", "em curso", 60, None), ("P2S-S1-B-GATES", "G", "aguardando", 5, "aguardando X"))
    bar.on_snapshot(s)
    bar.show()
    assert bar.session_chips and all(c.on_dark for c in bar.session_chips.values())
    store = {"key": C.DEFAULT}
    mgr = Q.ThemeManager(load_key=lambda: store["key"], save_key=lambda k: store.update(key=k), app=app)
    old = (app.palette(), app.styleSheet(), app.font())
    shots: dict[str, list[tuple]] = {}
    try:
        for theme in C.THEMES:
            mgr.apply(theme)
            app.processEvents()
            shots[theme.key] = [_chip_probe(c) for c in bar.session_chips.values()]            # fundo/contorno: o glifo muda com a fonte do tema, a cor nao
    finally:
        mgr.apply(C.get(C.DEFAULT))
        mgr.close()
        app.setPalette(old[0])
        app.setStyleSheet(old[1])
        app.setFont(old[2])
        app.processEvents()
    first = shots[C.THEMES[0].key]
    assert all(v == first for v in shots.values()), "o chip da barra mudou com o tema"
    img = next(iter(bar.session_chips.values())).grab().toImage()
    mid = QColor(img.pixelColor(img.width() // 2, 3))                                       # faixa de fundo do chip, longe do texto
    assert _lum(mid) < 0.05, "o chip da barra tem de ser escuro"


def test_engine_chip_has_a_live_dot_and_vray_mode_only_when_declared(gui):
    from agent_bar.activity import EngineRun
    from agent_bar.window import EngineChip
    chip = EngineChip(EngineRun("vray", "V-Ray", 1, 100.0))
    chip.tick(165.0)
    assert chip.dot.text() == "●" and "CPU" not in chip.clock.text() and "GPU" not in chip.clock.text()
    chip.mode = "gpu"
    chip.tick(165.0)
    assert chip.clock.text().startswith("V-Ray GPU")
    from agent_bar.window import CHIP_LABEL_MAX
    chip.run = EngineRun("vray", "V-Ray ×12", 1, 100.0)
    chip.tick(100.0 + 3 * 3600)
    assert len(chip.clock.text()) <= CHIP_LABEL_MAX and chip.clock.text().endswith("3:00:00")


def test_bar_shows_render_progress_from_live_spans_and_hides_it_otherwise(gui, monkeypatch):  # noqa: F811
    import datetime as dt
    from types import SimpleNamespace

    from agent_bar import window as W
    from agent_bar.bar_widgets import Featured
    bar, app, tmp = gui
    s = snap(tmp)
    bar.on_snapshot(s)
    assert bar.workflow.text() == "" and not bar.workflow.isVisibleTo(bar)
    monkeypatch.setattr(W, "featured_workflow", lambda *a: Featured("Render 5/8", "câmera frente", 0.625, ""))
    bar.on_snapshot(s)
    assert bar.workflow.text() == "Render 5/8" and bar.workflow.isVisibleTo(bar)
    assert bar.workflow.step.text() == "câmera frente" and bar.workflow.meter.fraction == 0.625
    monkeypatch.setattr(W, "featured_workflow", lambda *a: None)
    bar.on_snapshot(s)
    assert bar.workflow.text() == ""

def test_ollama_and_codex_icons_show_only_with_real_connection_and_keep_activity_separate(gui):  # noqa: F811
    from agent_bar.activity import Activity, AgentActivity
    from agent_bar.models import AgentStatus, Level
    bar, app, tmp = gui
    s = snap(tmp)
    s.ollama = AgentStatus("Ollama", Level.GRAY, "Desligado", "servidor local :11434 nao respondeu")
    s.codex = AgentStatus("Codex", Level.GRAY, "Nao instalado", "CLI nao encontrada")
    bar.on_snapshot(s)
    assert not bar.agent_boxes["Ollama"].isVisibleTo(bar) and not bar.agent_boxes["Codex"].isVisibleTo(bar)
    s.ollama = AgentStatus("Ollama", Level.GREEN, "Conectado", "servidor local :11434 respondeu")
    s.activity = {**s.activity, "Ollama": AgentActivity(Activity.IDLE, lines=["nenhum modelo carregado"])}
    bar.on_snapshot(s)
    assert bar.agent_boxes["Ollama"].isVisibleTo(bar)
    ic = bar.icons["Ollama"]
    assert ic.level is Level.GREEN and ic.activity is Activity.IDLE and not ic.working        # conectado != trabalhando
    assert "nenhum modelo carregado" in ic.toolTip() and "conexão" in ic.toolTip()


def test_local_agent_boxes_follow_minimize_and_the_agents_preference_without_a_new_snapshot(gui):  # noqa: F811
    from agent_bar.models import AgentStatus, Level
    bar, app, tmp = gui
    s = snap(tmp)
    s.ollama = AgentStatus("Ollama", Level.GREEN, "Conectado", "servidor local :11434 respondeu")
    bar.on_snapshot(s)
    box = bar.agent_boxes["Ollama"]
    assert box.isVisibleTo(bar)
    bar.settings.minimized = True
    bar._apply_group_visibility()
    assert not box.isVisibleTo(bar)
    bar.settings.minimized = False
    bar._apply_group_visibility()
    assert box.isVisibleTo(bar)
    bar.settings.bar_mode, bar.settings.show_agents = "custom", False                   # a preferencia so vale no modo personalizado
    bar._apply_group_visibility()
    assert not box.isVisibleTo(bar)


def test_bar_has_the_brand_block_with_a_local_logo_and_hides_it_when_minimized(gui):  # noqa: F811
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    b = bar.brand
    assert (b.name.text(), b.sub.text()) == ("Plan2Space", "P2S Studio")
    assert b.logo.pixmap() is not None and not b.logo.pixmap().isNull()             # asset local do repositório
    assert b.isVisibleTo(bar)
    bar.settings.minimized = True
    bar._apply_group_visibility()
    assert not b.isVisibleTo(bar)


def test_agent_subline_only_states_what_the_reading_proves():
    from agent_bar.activity import Activity, AgentActivity
    from agent_bar.window import agent_subline, agent_title
    assert agent_subline(AgentActivity(Activity.RUNNING, running=1)) == "ativo"
    assert agent_subline(AgentActivity(Activity.RUNNING, running=3)) == "ativos"
    assert agent_title("Claude", AgentActivity(Activity.RUNNING, running=3)) == "Claude 3"
    assert agent_title("GitHub", AgentActivity(Activity.IDLE)) == "GitHub"          # sem execução comprovada, sem número
    assert agent_subline(AgentActivity(Activity.IDLE)) == "ocioso"
    assert agent_subline(AgentActivity(Activity.UNKNOWN)) == "sem leitura"           # sem leitura nunca vira "ocioso"
    assert agent_subline(AgentActivity(Activity.STALE)) == "sem leitura"
    assert agent_subline(AgentActivity(Activity.WAITING_RESOURCE)) == "aguardando"


def test_agent_sublines_follow_minimize_and_agents_pref(gui):  # noqa: F811
    bar = gui[0]
    assert bar.sublabels and not bar.sublabels["Claude"].isHidden()
    bar.toggle_minimized()
    assert all(w.isHidden() for w in bar.sublabels.values())
    bar.toggle_minimized()
    bar.set_show("agents", False)
    assert all(w.isHidden() for w in bar.sublabels.values())


def test_bar_is_pill_shaped_radius_is_half_the_height(gui):  # noqa: F811
    bar = gui[0]
    assert bar.pill_radius() == min(bar.height(), bar.width()) / 2.0 - 1
    assert bar.pill_radius() > 16


def test_summary_footer_counts_sessions_and_says_unavailable_when_unread():
    from agent_bar import window as W
    view = _p2s(("P2S-S1-A-RENDER", "RENDER", "aguardando", 60, "revisão"), ("P2S-S1-B-X", "X", "concluída", 60, ""))
    html = W.summary_html(view, None)
    assert "Sessões totais:</b> 2" in html and "1 aguardando" in html and "1 concluída(s)" in html
    assert "PRs por repo:</b> indisponível" in html and "Última atualização" in html
    assert "Sessões totais:</b> —" in W.summary_html(None, None)


def test_banner_is_green_only_when_the_read_is_good_and_nothing_waits():
    from agent_bar import window as W
    from agent_bar.inbox import Inbox
    ok = Inbox(state="lido", reason="")
    assert W.banner_style(ok) == W.BANNER_OK
    assert W.banner_style(Inbox(state="indisponivel", reason="x")) == W.BANNER_WAIT


def test_locks_card_states_free_busy_and_unread():
    import datetime as dt

    from agent_bar.p2s_sessions import LockRow, P2SView
    from agent_bar.panel_cards import lock_states
    now = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)
    free = {r[0]: r[1] for r in lock_states(P2SView(root="x"), now, [])}   # processos lidos, nenhum motor vivo
    assert free == {"SketchUp lock": "livre", "gpu.lock (V-Ray GPU)": "livre"}
    busy = lock_states(P2SView(root="x", locks=[LockRow("sketchup.lock", "S1", now - dt.timedelta(minutes=5))]), now, [])
    assert busy[0][1] == "ocupado" and "S1" in busy[0][2] and "5 min" in busy[0][2] and busy[1][1] == "livre"
    unread = lock_states(None, now)
    assert [r[1] for r in unread] == ["sem leitura", "sem leitura"]               # nunca "livre" sem leitura
    assert lock_states(P2SView(root="x", error="sem pasta"), now)[0][1] == "sem leitura"
    extra = lock_states(P2SView(root="x", locks=[LockRow("other.lock", "S2", now)]), now)
    assert extra[-1][0] == "other.lock" and extra[-1][1] == "ocupado"


def test_bar_wider_than_a_narrow_secondary_monitor_shrinks_and_stays_on_it(gui, monkeypatch):  # noqa: F811
    """Multi-monitor/DPI: saved x on a 864 px logical (1080 px physical, 1.25) portrait monitor; the width was computed on the big one."""
    from agent_bar import geometry as geo
    from agent_bar import window as W
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    small = geo.Rect(3840, 0, 864, 1536)
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 2560, 1440), small])
    bar.settings.bar_w = 0
    bar.resize(1462, 65)                                                          # largura herdada do monitor grande
    bar.move(small.left, 577)
    bar._reclamp()
    assert bar.width() <= small.width - W.SCREEN_MARGIN
    assert small.left <= bar.x() and bar.x() + bar.width() <= small.right
    bar.settings.bar_w = 1313                                                     # largura guardada para o monitor grande
    bar._reclamp()
    assert bar.width() <= small.width - W.SCREEN_MARGIN and bar.x() + bar.width() <= small.right


def test_visible_bar_shrinks_to_a_narrow_monitor_even_with_a_stale_layout_minimum(gui, monkeypatch):  # noqa: F811
    """Real window (shown): a width computed on the big monitor kept the window wider than the 864 px one because the layout
    minimum was stale after groups were shed; the fit must reactivate the layout and end inside the monitor."""
    from agent_bar import geometry as geo
    from agent_bar import window as W
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    assert bar.width() > 800                                                       # largura natural no monitor grande
    small = geo.Rect(0, 0, 600, 900)
    monkeypatch.setattr(W, "screen_bounds", lambda: [small])
    bar.settings.bar_w = 0
    bar._reclamp()
    app.processEvents()
    assert bar.width() <= max(W.BAR_W, small.width - W.SCREEN_MARGIN)
    assert bar.shed_more.text().startswith("+") and bar.shed_more.toolTip()       # o que sumiu e avisado


def test_details_panel_text_is_light_on_the_dark_panel_in_a_light_theme(gui):  # noqa: F811
    """Real window, tema claro do Felipe: titulos de grupo e cards saiam com texto escuro sobre o fundo escuro fixo (renderizado)."""
    from agent_bar.cockpit.ui import mission as M
    from agent_bar.cockpit.ui.theme import catalog
    from agent_bar.cockpit.ui.theme.qt import manager
    bar, app, tmp = gui
    saved = manager().current
    manager().current = catalog.get("terracotta")
    try:
        bar.on_snapshot(snap(tmp))
        d = bar.details
        d.show()
        app.processEvents()
        lab = d.sessions_panel.empty                                               # sem sessão: o rótulo "Nenhuma sessão P2S declarada"
        assert lab.isVisible()
        top_left = lab.mapTo(d, lab.rect().topLeft())
        img = d.grab().toImage()
        bright = sum(1 for x in range(lab.width()) for y in range(lab.height())
                     if M._luminance(img.pixelColor(top_left.x() + x, top_left.y() + y)) > 0.3)
        assert bright > 20, bright                                                 # texto CLARO renderizado sobre o fundo escuro
        assert M._luminance(M._c(d.body, "text")) > 0.5 and M._luminance(M._c(d.body, "surface")) < 0.1
    finally:
        manager().current = saved
        d.hide()


def test_panel_titlebar_shows_the_app_logo_when_the_asset_exists(gui):  # noqa: F811
    """REFERENCE-UI: logo no cabecalho do painel; o asset e do proprio repo (launchers/agent_bar.ico)."""
    from agent_bar.window import BRAND_ICON
    bar, app, tmp = gui
    t = bar.details.titlebar
    assert BRAND_ICON.is_file()
    assert t.logo.pixmap() is not None and not t.logo.pixmap().isNull() and not t.logo.isHidden()


def test_footer_buttons_carry_a_vector_icon(gui):  # noqa: F811
    """REFERENCE-UI: botoes do rodape com icone; cada um desenha pixels no pixmap."""
    bar, app, tmp = gui
    d = bar.details
    for key, b in d.buttons.items():
        icon = b.icon()
        assert not icon.isNull(), key
        img = icon.pixmap(16, 16).toImage()
        assert sum(1 for x in range(16) for y in range(16) if img.pixelColor(x, y).alpha() > 40) > 8, key


@pytest.mark.parametrize("ollama", [True, False], ids=["ollama-live", "ollama-off"])
@pytest.mark.parametrize("monitor_w", [864, 600])
def test_the_visible_bar_fits_narrow_monitors_with_its_irreducible_content(screen_font, gui, monkeypatch, monitor_w, ollama):  # noqa: F811
    """The minimum content (Claude, GitHub, "para você" badge, Cockpit, gear, the "+N" of what was shed) must fit the narrow
    monitor: 864 logical px is the 1080p@125% second monitor. The badge shortens to "⚑ ?" (full text stays in the tooltip),
    the brand drops to its logo, and live local agents (even the first) go to "+N" before the bar would leave the monitor.

    Measured in a real screen font: what the bar asks for depends on it (836 px in Arial, 802 px in Segoe UI, against the
    824 px the 864 px monitor gives), so the badge is expected short exactly when the bar would not fit as it is."""
    import agent_bar.collectors as col
    from agent_bar import geometry as geo
    from agent_bar import window as W
    if not ollama:
        monkeypatch.setattr(col, "probe_ollama", lambda *a, **k: False)
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    natural = bar.width()                                                          # natural width on the big monitor:
    assert natural == bar.layout().sizeHint().width() and not bar._compact and not bar._shed   # all of it, nothing cut
    assert natural > 600 - W.SCREEN_MARGIN                                         # and the narrowest monitor here always costs something
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, monitor_w, 900)])
    bar.settings.bar_w = 0
    bar._reclamp()
    app.processEvents()
    cap = max(geo.MIN_BAR_W, monitor_w - W.SCREEN_MARGIN)                          # the bar's own limit: the monitor less the margin
    assert bar.width() <= cap, (bar.width(), cap, bar.layout().sizeHint().width())
    assert bar.minimumWidth() <= cap                                               # no stale minimum left behind
    short = natural > cap
    assert ("badge" in bar._compact) is short and bar.human_badge.isVisible()
    assert ("para você" not in bar.human_badge.text()) is short                    # shortened when it has to be, and only then
    assert "para você" in bar.human_badge.toolTip() or "indisponível" in bar.human_badge.toolTip()   # nothing is lost, only moved


def test_the_badge_is_the_first_cut_and_happens_only_when_the_bar_would_not_fit(screen_font, gui, monkeypatch):  # noqa: F811
    """The monitor is sized from the measured bar, so the cut is exercised in any font: with exactly the room the bar asks
    for nothing is cut; one pixel short, the "para você" badge shortens and nothing else does."""
    from agent_bar import geometry as geo
    from agent_bar import window as W
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    natural = bar.width()

    def on_monitor(width: int) -> None:
        monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, width, 900)])
        bar.settings.bar_w = 0
        bar._reclamp()
        app.processEvents()

    on_monitor(natural + W.SCREEN_MARGIN)
    assert bar.width() == natural and bar._compact == set() and bar._shed == set() and bar._shed_agents == set()
    assert "para você" in bar.human_badge.text()
    on_monitor(natural + W.SCREEN_MARGIN - 1)
    assert bar._compact == {"badge"} and bar._shed == set() and bar._shed_agents == set()
    assert bar.width() < natural and bar.human_badge.isVisible() and "para você" not in bar.human_badge.text()
    assert "para você" in bar.human_badge.toolTip() or "indisponível" in bar.human_badge.toolTip()


def test_a_wide_monitor_again_restores_the_full_badge_and_brand(gui, monkeypatch):  # noqa: F811
    from agent_bar import geometry as geo
    from agent_bar import window as W
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    natural = bar.width()
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 600, 900)])
    bar.settings.bar_w = 0
    bar._reclamp()
    app.processEvents()
    assert bar._compact and not bar.brand.name.isVisible()
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 4000, 1200)])
    bar._reclamp()
    app.processEvents()
    assert bar._compact == set() and bar.brand.name.isVisible() and "para você" in bar.human_badge.text()
    assert bar.width() == natural


def test_a_brand_without_its_logo_keeps_its_text_even_when_compact(gui):  # noqa: F811
    bar, app, _ = gui
    bar.brand.logo.setVisible(False)                                               # the asset is missing: the text IS the brand
    bar.brand.set_compact(True)
    assert bar.brand.name.isVisibleTo(bar.brand) and bar.brand.sub.isVisibleTo(bar.brand)


def test_ollama_and_codex_have_recognisable_logos_that_paint():
    from PySide6.QtGui import QColor, QImage, QPainter

    from agent_bar import window as W
    for name in ("Ollama", "Codex"):
        img = QImage(64, 64, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W.LOGO_PAINTERS[name](p, 64.0, 0, W.AGENT_COLOR[name])
        p.end()
        painted = sum(1 for x in range(64) for y in range(64) if img.pixelColor(x, y).alpha() > 0)
        assert painted > 600, (name, painted)                                      # a real glyph, not a monogram dot
    assert W.LOGO_PAINTERS["Ollama"] is not W.LOGO_PAINTERS["Codex"]


def test_glyph_icons_carry_one_image_per_screen_scale(gui):  # noqa: F811
    from agent_bar.cockpit.ui import mission as M
    ic = M.glyph_icon("cpu", size=16)
    scaled = {ic.pixmap(16, 16).devicePixelRatio()}
    from PySide6.QtCore import QSize
    for dpr in (1.0, 1.5, 2.0, 3.0):
        pm = ic.pixmap(QSize(16, 16), dpr)
        assert pm.width() >= round(16 * dpr), (dpr, pm.width())                    # sharp: physical pixels >= logical * scale
        scaled.add(pm.devicePixelRatio())
    assert len(scaled) > 1


def test_group_separators_follow_their_groups_and_the_panel_scrollbar_is_thin(gui):  # noqa: F811
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    app.processEvents()
    assert bar.sep_agents.width() == 1 and bar.sep_agents.height() > 20           # discreet vertical rule
    bar.toggle_minimized()                                                         # the real path, with the bar shown
    app.processEvents()
    assert not bar.sep_agents.isVisible() and not bar.sep_res.isVisible()          # minimised: icon only, no rules
    assert (bar.width(), bar.height()) == (44, 44)
    assert "QScrollBar:vertical" in bar.details.scroll.styleSheet() and "width:8px" in bar.details.scroll.styleSheet()


def test_roles_card_shows_the_measured_state_and_the_stale_reading_age(gui):  # noqa: F811
    from agent_bar.activity import Activity, AgentActivity
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    app.processEvents()
    a = next((x for x in [*bar.snap.agents(), *bar.snap.local_agents()] if x.name == "Ollama"), None)
    assert a is not None
    now = 1_000_000.0
    bar.snap.activity["Ollama"] = AgentActivity(Activity.IDLE, at=now - 7200.0)
    bar._apply_activity(a, now)
    text = bar._executed["Ollama"]
    assert text == "telemetria vencida · última leitura há 2 h"                       # readable, not "7200 s"
    assert bar.details.roles_card._now["Ollama"].text().startswith("agora: telemetria vencida")


def test_the_panel_footer_is_one_row_of_buttons(gui, monkeypatch):  # noqa: F811
    from agent_bar import geometry as geo
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    bar.show()
    d = bar.details
    monkeypatch.setattr(type(d), "area", lambda self: geo.Rect(0, 0, 3000, 1400), raising=False)   # a wide monitor
    d.show()
    d.fit()
    app.processEvents()
    ys = {b.mapTo(d, b.rect().topLeft()).y() for b in [*d.buttons.values(), d.mode_button]}
    assert max(ys) - min(ys) < 8 and len(d.buttons) == 5                                      # a low footer: one row, nothing wrapped


def test_the_panel_footer_wraps_on_a_narrow_monitor(gui, monkeypatch):  # noqa: F811
    from agent_bar import geometry as geo
    from agent_bar import window as W
    bar, app, tmp = gui
    bar.on_snapshot(snap(tmp))
    d = bar.details
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, 700, 900)])
    monkeypatch.setattr(type(d), "area", lambda self: geo.Rect(0, 0, 700, 900), raising=False)
    d.fit()
    positions = {d._footer_grid.getItemPosition(i)[:2] for i in range(d._footer_grid.count())}
    assert d._footer_cols == 3 and max(r for r, _ in positions) == 1                 # two rows: no button is clipped
    monkeypatch.setattr(type(d), "area", lambda self: geo.Rect(0, 0, 3000, 1400), raising=False)
    d.fit()
    assert d._footer_cols == 6 and {r for r, _ in {d._footer_grid.getItemPosition(i)[:2] for i in range(d._footer_grid.count())}} == {0}
