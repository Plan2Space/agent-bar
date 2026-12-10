"""Barra em monitor estreito com conteúdo vivo (MC-R21): sessão em execução, executor vivo e progresso de render
aparecem antes de agente ocioso e do texto da marca. Dados do cenário de demonstração (sintéticos).

O relógio é fixo, e as conclusões vêm de varreduras de largura, na fonte padrão dos testes. A altura em fonte real
fica em test_panel_text_fit.py."""
from __future__ import annotations

import datetime as dt
import re

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QDialog, QLabel

from agent_bar import bar_widgets, session_views, trace_view
from agent_bar import demo_scenarios as demo
from agent_bar import geometry as geo
from agent_bar import layout_prefs as lp
from agent_bar import window as W
from agent_bar.activity import Activity, EngineRun
from agent_bar.bar_widgets import Featured, featured_workflow
from agent_bar.cockpit.ui import mission as M
from agent_bar.cockpit.ui.mission import SessionView, progress_model
from agent_bar.p2s_sessions import LockRow, P2SView, SessionRow
from tests.real_fonts import fonts, real_font  # noqa: F401
from tests.test_agent_bar import gui  # noqa: F401

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
SWEEP = range(480, 2400, 20)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    fix_clock(monkeypatch)


def fix_clock(monkeypatch) -> None:
    """A barra no relógio do cenário de demonstração (outros arquivos de teste também usam)."""
    monkeypatch.setattr(W, "bar_sessions", lambda view, heartbeats=None: session_views.bar_sessions(view, NOW, heartbeats))
    monkeypatch.setattr(W, "featured_workflow", lambda runs, rows, _now: bar_widgets.featured_workflow(runs, rows, NOW))
    monkeypatch.setattr(W, "live_vray_mode", lambda runs, _now: trace_view.live_vray_mode(runs, NOW))
    monkeypatch.setattr(W.Bar, "wall", staticmethod(NOW.timestamp))           # idade dos agentes e cronômetros


def _demo(tmp_path):
    """Cenário E no relógio do teste, inclusive o carimbo do arquivo de spans (que seria o da máquina)."""
    snap = demo.build("E", tmp_path, now=NOW)
    for run in snap.runs.runs:
        run.spans.mtime = NOW
    return snap


def _flush(app) -> None:
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _resize_screen(bar, app, monkeypatch, width: int) -> None:
    monkeypatch.setattr(W, "screen_bounds", lambda: [geo.Rect(0, 0, width, 1536)])
    bar.settings.bar_w = 0
    bar._reclamp()
    _flush(app)


def _narrow(bar, app, monkeypatch, width: int, tmp_path, snap=None) -> None:
    bar.on_snapshot(snap or _demo(tmp_path))
    bar.show()
    _flush(app)
    _resize_screen(bar, app, monkeypatch, width)


def _session(**kw) -> SessionView:
    base = dict(id="s1", name="Layout", state=Activity.RUNNING, stage="testando variações", heartbeat_age_s=1.0,
                progress=progress_model(current=4, total=6, unit="variações"))
    base.update(kw)
    return SessionView(**base)


def _crowd(monkeypatch, tmp_path, sessions: list[SessionView]):
    """Cenário E com as sessões dadas e dois executores vivos."""
    monkeypatch.setattr(W, "bar_sessions", lambda *_a, **_k: (list(sessions), 0))
    snap = _demo(tmp_path)
    snap.engines = [EngineRun("vray", "V-Ray", 7007, NOW.timestamp() - 330),
                    EngineRun("sketchup", "SketchUp", 7008, NOW.timestamp() - 400)]
    return snap


def _live_whole(bar) -> bool:
    """TODA sessão e TODO executor aparecem, e o progresso com a etapa."""
    chips = [*bar.session_chips.values(), *bar.engine_chips.values()]
    step = not bar.workflow.step.text() or bar.workflow.step.isVisibleTo(bar)
    return all(c.isVisibleTo(bar) for c in chips) and bar.workflow.isVisibleTo(bar) and step


def _quiet_shown(bar) -> list[str]:
    """Texto parado à vista: o que sai antes de os recursos encolherem."""
    shown = {"nome da marca": bar.brand.name, "PRs": bar.pr, "resumo de sessões": bar.p2s_chip}
    shown.update({f"{n} ocioso": bar.sublabels[n] for n in bar.labels if bar._is_idle(n)})
    return [name for name, w in shown.items() if w.isVisibleTo(bar)]


def _idle_shown(bar) -> list[str]:
    """Tudo o que precisa ter saído antes de sessão, executor ou progresso encolherem."""
    decor = {"logo": bar.brand, "recursos": bar.resources}
    return _quiet_shown(bar) + [name for name, w in decor.items() if w.isVisibleTo(bar)]


def test_idle_things_give_way_before_anything_alive(real_font, gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui                                       # fonte real: a medida estrita é a da tela
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    seen = set()
    for width in reversed(SWEEP):                                                   # estreitando
        _resize_screen(bar, app, monkeypatch, width)
        alive = (any(c.isVisibleTo(bar) for c in bar.session_chips.values())
                 and bar.engine_chips["vray"].isVisibleTo(bar) and bar.workflow.isVisibleTo(bar))
        idle = bar.brand.name.isVisibleTo(bar) or bar.sublabels["GitHub"].isVisibleTo(bar)
        seen.add((alive, idle))
        assert bar.width() <= width, (width, bar.width())                             # nunca maior que o monitor
        assert bar.width() <= max(width - W.SCREEN_MARGIN, geo.MIN_BAR_W), (width, bar.width())
        assert bar.icons["GitHub"].isVisibleTo(bar) and bar.cockpit_btn.isVisibleTo(bar)
    assert (True, False) in seen          # há largura em que o parado já saiu e o vivo continua inteiro
    assert (False, True) not in seen      # e nunca o contrário
    assert bar.workflow.text() == "Render 5/8"


def test_on_a_wide_monitor_nothing_is_cut(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    assert bar._shed == set() and bar._compact == set()
    assert _live_whole(bar)
    assert bar.brand.name.isVisibleTo(bar) and bar.sublabels["GitHub"].isVisibleTo(bar)
    assert bar.resources.isVisibleTo(bar)


@pytest.mark.parametrize("count", [2, 3])
def test_at_any_width_nothing_idle_is_shown_while_something_alive_is_cut(gui, monkeypatch, tmp_path, count):  # noqa: F811
    bar, app, _ = gui
    sessions = [_session(id=f"s{i}", name=f"Sessão {i}") for i in range(count)]
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, sessions))
    assert len(bar.session_chips) == count and len(bar.engine_chips) == 2
    cut = whole = 0
    for width in [*SWEEP, *reversed(SWEEP)]:                                        # estreitando e alargando a mesma barra
        _resize_screen(bar, app, monkeypatch, width)
        if _live_whole(bar):
            whole += 1
        else:
            cut += 1
            assert _idle_shown(bar) == [], (width, sorted(bar._shed), sorted(bar._compact))
        if "extra" in bar._compact or "resources" in bar._shed:                     # recursos encolhidos ou fora
            assert _quiet_shown(bar) == [], (width, sorted(bar._shed), sorted(bar._compact))
    assert cut and whole                                                            # a varredura passou pelos dois casos


def test_the_single_remaining_chip_is_the_running_session(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    sessions = [_session(id="waits", name="Esperando", state=Activity.WAITING_RESOURCE),
                _session(id="runs", name="Rodando")]
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, sessions))
    seen = 0
    for width in SWEEP:
        _resize_screen(bar, app, monkeypatch, width)
        if "one_chip" in bar._compact and "sessions" not in bar._shed:
            seen += 1
            assert [sid for sid, c in bar.session_chips.items() if c.isVisibleTo(bar)] == ["runs"], width
    assert seen


def test_the_same_content_at_the_same_width_is_not_cut_again(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 864, tmp_path)
    bar._fit_width()
    _flush(app)
    cuts = (set(bar._shed), set(bar._compact), bar.width())
    calls: list[int] = []
    real = bar._needed_width
    monkeypatch.setattr(bar, "_needed_width", lambda: calls.append(1) or real())
    bar._fit_width()
    bar._fit_width()
    assert len(calls) == 2                                                          # uma medida por ajuste, sem refazer o corte
    assert (set(bar._shed), set(bar._compact), bar.width()) == cuts
    calls.clear()
    _resize_screen(bar, app, monkeypatch, 480)
    assert len(calls) > 2                                                           # outra largura: refaz


def test_a_wider_text_of_the_same_length_is_cut_again(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)

    def fit():
        bar._fit_width()
        _flush(app)
        return set(bar._shed), set(bar._compact), bar.width()

    bar.workflow.show_model(Featured("x" * 12, "", 0.5, "t"))
    fit()
    _resize_screen(bar, app, monkeypatch, bar.layout().sizeHint().width() + W.SCREEN_MARGIN + 10)   # cabe justo
    before = fit()
    # o mesmo texto pedindo muito mais largura, como letras largas numa fonte proporcional (a fonte offscreen é fixa)
    bar.workflow.title.setStyleSheet("font-size: 30px;")
    after = fit()
    bar._fit_cache = None
    assert after == fit() and after != before                                       # igual a um corte feito do zero


def test_a_running_session_is_not_the_one_left_out_of_the_bar():
    waiting = {f"w{i}": SessionRow(f"w{i}", "t", "aguardando", NOW, "algo") for i in range(session_views.CHIP_MAX)}
    view = P2SView(root="r", sessions=list(waiting.values()))
    running = _session(id="runs", name="Rodando")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(session_views, "merge_views", lambda views, *_a: [*views, running])    # a viva chega por último
        shown, extra = session_views.bar_sessions(view, NOW)
    assert [v.id for v in shown] == ["w0", "w1", "runs"] and extra == 1


def test_a_taller_content_makes_the_bar_taller_instead_of_clipping(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    start = bar.height()
    assert start >= W.BAR_H
    bar.resources.setMinimumHeight(start + 30)                                      # fonte ou escala de tela maiores
    bar._fit_width()
    _flush(app)
    assert bar.height() >= start + 30


@pytest.mark.parametrize("width", [640, 864, 1300, 3840])
def test_nothing_overlaps_at_any_width(gui, monkeypatch, tmp_path, width):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, width, tmp_path)
    lay = bar.layout()
    boxes = [lay.itemAt(i).geometry() for i in range(lay.count())
             if lay.itemAt(i).widget() is None or lay.itemAt(i).widget().isVisibleTo(bar)]
    boxes = sorted((b for b in boxes if b.width() > 0), key=lambda b: b.x())
    assert all(a.x() + a.width() <= b.x() for a, b in zip(boxes, boxes[1:]))
    assert boxes[-1].x() + boxes[-1].width() <= bar.width()


@pytest.mark.parametrize("engines, expected", [(None, "sem leitura"), ([], "0/2")], ids=["unread", "read"])
def test_the_bar_does_not_call_a_lock_free_without_the_process_table(gui, monkeypatch, tmp_path, engines, expected):  # noqa: F811
    bar, _, _ = gui
    snap = _demo(tmp_path)
    snap.p2s, snap.engines = P2SView(root=str(tmp_path)), engines
    models = []
    real = bar.resources.set_model
    monkeypatch.setattr(bar.resources, "set_model", lambda m: models.append(m) or real(m))
    bar.on_snapshot(snap)
    assert next(r.value for r in models[-1].rows if r.key == "lock") == expected


def test_the_bar_warns_about_the_gpu_lock_like_the_panel_does(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, _, _ = gui
    snap = _demo(tmp_path)
    snap.p2s = P2SView(root=str(tmp_path), locks=[LockRow("sketchup.lock", "S1", NOW)])
    snap.engines = [EngineRun("vray", "V-Ray", 7007, None)]                          # V-Ray vivo, gpu.lock ausente
    models = []
    real = bar.resources.set_model
    monkeypatch.setattr(bar.resources, "set_model", lambda m: models.append(m) or real(m))
    bar.on_snapshot(snap)
    assert next(r.value for r in models[-1].rows if r.key == "lock") == "1/2 · sem lock"


@pytest.mark.parametrize("name", ["Claude", "GitHub"])
def test_an_agent_that_stops_being_idle_changes_the_cut_key(gui, monkeypatch, tmp_path, name):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 864, tmp_path)
    bar._agent_state[name] = Activity.IDLE
    idle = bar._fit_key(824, 824)
    bar._agent_state[name] = Activity.FAILED                          # "ocioso" e "falhou" têm o mesmo nº de letras
    assert bar._fit_key(824, 824) != idle


def test_a_child_window_of_the_bar_is_not_part_of_the_cut_key(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    before = bar._fit_key(800, 800)
    child = QDialog(bar)                                    # filha da barra, mas janela própria (como o menu dela)
    QLabel("conteúdo que não está na barra", child)
    assert bar._fit_key(800, 800) == before


def test_text_from_a_file_is_not_rendered_as_html_in_the_workflow_tooltip(gui):  # noqa: F811
    bar, _, _ = gui
    bar.workflow.show_model(Featured("t", "s", None, "<img src=x>\n<b>nome</b>"))
    tip = bar.workflow.toolTip()
    assert "&lt;img src=x&gt;<br>&lt;b&gt;nome&lt;/b&gt;" in tip and "<img" not in tip


def test_without_a_live_render_the_running_session_with_measured_progress_is_featured():
    f = featured_workflow(None, [_session()], NOW)
    assert (f.title, f.step) == ("Layout 67%", "testando variações")
    assert f.fraction == pytest.approx(4 / 6) and "4/6 variações" in f.tooltip


@pytest.mark.parametrize("change", [{"progress": None}, {"progress": progress_model()}, {"heartbeat_age_s": 900.0},
                                    {"state": Activity.WAITING_RESOURCE}],
                         ids=["no-progress", "indeterminate", "stale-heartbeat", "waiting"])
def test_nothing_is_featured_without_a_running_session_with_measured_progress(change):
    assert featured_workflow(None, [_session(**change)], NOW) is None


def test_a_long_step_is_shortened_on_the_bar_and_whole_in_the_tooltip():
    long = "otimizando o layout da suíte com guarda-roupa variando faces, posição e profundidade"
    f = featured_workflow(None, [_session(stage=long)], NOW)
    assert len(f.step) <= 30 and f.step.endswith("…") and long in f.tooltip


@pytest.mark.parametrize("running, stopped", [("Ollama", "Codex"), ("Codex", "Ollama")])
def test_the_stopped_local_agent_leaves_before_the_running_one(gui, monkeypatch, tmp_path, running, stopped):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    bar._local_live.update({running: True, stopped: True})
    bar._agent_state.update({running: Activity.RUNNING, stopped: Activity.IDLE})
    bar._apply_group_visibility()
    bar._shed_agent_boxes(bar._needed_width() - 1)                                    # falta 1 px: sai exatamente um
    assert bar._shed_agents == {stopped}


def _steady(bar) -> set[str]:
    """O que é parado ou medida da máquina e está à vista."""
    shown = set(_idle_shown(bar))
    shown |= {f"caixa {n}" for n, box in bar.agent_boxes.items() if box.isVisibleTo(bar)}
    if bar.resources.isVisibleTo(bar) and not bar.resources.hidden_names():
        shown.add("segunda coluna de recursos")
    return shown


@pytest.mark.parametrize("count", [1, 2, 3])
def test_narrowing_never_brings_back_anything_idle_or_any_resource(gui, monkeypatch, tmp_path, count):  # noqa: F811
    bar, app, _ = gui
    sessions = [_session(id=f"s{i}", name=f"Sessão {i}") for i in range(count)]
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, sessions))
    previous = _steady(bar)
    assert previous
    for width in range(2400, 470, -10):
        _resize_screen(bar, app, monkeypatch, width)
        now = _steady(bar)
        assert now <= previous, (width, sorted(now - previous))
        previous = now


def _omitted(bar) -> list[str]:
    """Os itens que a dica do "+N" lista (a lista entre parênteses dos recursos é um item só)."""
    listed = re.sub(r" \([^)]*\)", "", bar.shed_more.toolTip().partition(": ")[2])
    return listed.split(", ") if listed else []


@pytest.mark.parametrize("name, label", [
    ("Layout", "V-Ray"),                                           # pílulas de larguras parecidas
    ("Layout", "V-Ray renderizando a suíte principal"),            # o executor é a pílula larga
    ("Sessão de layout da suíte com nome bem comprido", "V-Ray"),  # a sessão é a pílula larga: tirá-la libera a coluna
])
def test_the_progress_block_gives_way_before_either_pill(gui, monkeypatch, tmp_path, name, label):  # noqa: F811
    bar, app, _ = gui
    snap = _crowd(monkeypatch, tmp_path, [_session(name=name)])
    snap.engines = [EngineRun("vray", label, 7007, NOW.timestamp() - 330)]
    _narrow(bar, app, monkeypatch, 3840, tmp_path, snap)
    pills_only = 0
    for width in range(2400, 350, -10):
        _resize_screen(bar, app, monkeypatch, width)
        session = next(iter(bar.session_chips.values())).isVisibleTo(bar)
        engine = bar.engine_chips["vray"].isVisibleTo(bar)
        if bar.workflow.isVisibleTo(bar):
            assert session and engine, (width, sorted(bar._shed))
        elif session and engine:
            pills_only += 1
            assert "progresso do workflow" in bar.shed_more.toolTip()
    assert pills_only                       # há largura em que as duas pílulas ficam e só o bloco saiu


def test_the_shrunk_resource_column_leaves_a_mark_on_the_bar(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    assert "parte dos recursos" not in bar.shed_more.toolTip()
    shrunk = 0
    for width in reversed(SWEEP):
        _resize_screen(bar, app, monkeypatch, width)
        rows = bar.resources.hidden_names()
        if not (rows and bar.resources.isVisibleTo(bar)):
            continue
        shrunk += 1
        assert bar.shed_more.isVisibleTo(bar)
        assert bar.shed_more.text() == f"+{len(_omitted(bar))}", (width, bar.shed_more.toolTip())
        assert f"parte dos recursos ({', '.join(rows)})" in bar.shed_more.toolTip()
    assert shrunk


def test_without_a_workflow_the_mark_does_not_claim_one_was_left_out(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    monkeypatch.setattr(W, "featured_workflow", lambda *_a: None)
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, [_session()]))
    assert not bar.workflow.text()
    cut = 0
    for width in range(2400, 350, -10):
        _resize_screen(bar, app, monkeypatch, width)
        cut += "sessions" in bar._shed                          # o corte passou do ponto em que o progresso sairia
        assert "progress" not in bar._shed, width
        assert "progresso do workflow" not in bar.shed_more.toolTip(), width
        if bar.shed_more.text():
            assert bar.shed_more.text() == f"+{len(_omitted(bar))}", (width, bar.shed_more.toolTip())
    assert cut


def test_the_mark_names_what_was_left_out_in_portuguese(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    sessions = [_session(id=f"s{i}", name=f"Sessão {i}") for i in range(3)]
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, sessions))
    seen: set[str] = set()
    for width in range(2400, 350, -10):
        _resize_screen(bar, app, monkeypatch, width)
        seen.update(_omitted(bar))
    assert set(W.Bar.SHED_ORDER) <= set(W.Bar.SHED_NAMES)       # todo grupo que pode sair tem nome
    assert not seen & {"prs", "strip", "resources", "progress", "sessions", "executors"}, seen
    assert {"PRs", "recursos"} <= seen


def test_a_new_session_chip_never_reads_zero_seconds(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    session = _session(started=NOW.timestamp() - 330)
    assert M.SessionChip(session).model.text == "Layout —"     # sem relógio lido ainda: sem número
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, [session]))
    assert bar.session_chips["s1"].model.text == "Layout 5:30"  # na barra já nasce com o tempo real


def test_widening_the_screen_at_once_clears_the_mark(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    whole = bar.width()
    narrowed = 0
    for width in SWEEP:
        _resize_screen(bar, app, monkeypatch, width)
        narrowed += bool(bar.resources.hidden_names())
        _resize_screen(bar, app, monkeypatch, 3840)                                  # um salto, sem passar pelas larguras do meio
        assert not bar.resources.hidden_names()
        assert bar.shed_more.text() == "" and not bar.shed_more.isVisibleTo(bar), (width, bar.shed_more.toolTip())
        assert bar.width() == whole, width
    assert narrowed


def test_a_hidden_agents_group_is_not_counted_as_omitted_for_lack_of_room(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    _narrow(bar, app, monkeypatch, 3840, tmp_path)
    bar._local_live.update({"Ollama": True, "Codex": True})
    bar._shed_agents = {"Ollama", "Codex"}
    bar._apply_group_visibility()
    assert "Ollama" in bar.shed_more.toolTip()
    prefs = bar._prefs()
    prefs.show["agents"] = False
    monkeypatch.setattr(bar, "_prefs", lambda: prefs)
    bar._apply_group_visibility()
    assert "Ollama" not in bar.shed_more.toolTip() and "Codex" not in bar.shed_more.toolTip()


@pytest.mark.parametrize("pref, never", [("sessions", {"resumo de sessões", "sessões"}), ("executors", {"executores", "progresso do workflow"}),
                                         ("resources", {"recursos"}), ("prs", {"PRs"})])
def test_a_group_switched_off_is_never_listed_as_left_out(gui, monkeypatch, tmp_path, pref, never):  # noqa: F811
    bar, app, _ = gui
    lp.set_mode(bar.settings, "custom", seed=True)
    setattr(bar.settings, f"show_{pref}", False)
    bar.apply_prefs()
    _narrow(bar, app, monkeypatch, 3840, tmp_path, _crowd(monkeypatch, tmp_path, [_session()]))
    assert bar._prefs().show[pref] is False
    listed: set[str] = set()
    for width in range(2400, 350, -10):
        _resize_screen(bar, app, monkeypatch, width)
        listed.update(_omitted(bar))
        assert not set(_omitted(bar)) & never, (width, bar.shed_more.toolTip())
    assert listed                                            # os outros grupos saíram e foram ditos


def test_without_a_resource_reading_the_mark_never_lists_resources(gui, monkeypatch, tmp_path):  # noqa: F811
    bar, app, _ = gui
    snap = _crowd(monkeypatch, tmp_path, [_session()])
    snap.host, snap.gpu, snap.queues = None, None, None
    _narrow(bar, app, monkeypatch, 3840, tmp_path, snap)
    assert not bar.resources.isVisibleTo(bar)
    listed: set[str] = set()
    for width in range(2400, 350, -10):
        _resize_screen(bar, app, monkeypatch, width)
        listed.update(_omitted(bar))
        assert "resources" not in bar._shed and "recursos" not in bar.shed_more.toolTip(), width
    assert listed
