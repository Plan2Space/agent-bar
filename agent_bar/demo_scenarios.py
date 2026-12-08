"""demo_scenarios.py — cenários de DEMONSTRAÇÃO A–F da MISSION-CONTROL-002 (§5, microtarefa MC-07).

Fixtures sintéticas, sem conteúdo privado (o agent-bar é público). Cada cenário devolve um `Snapshot` com
`observation.source == "demonstração"`: a barra e o painel põem "DEMONSTRAÇÃO" no título, e nada daqui aparece como
execução real (MC-R39: fixture só para demonstração, marcada). Onde existe leitor real, o cenário passa por ele: os spans
de render (cenário E) são gravados num `spans.jsonl` temporário e lidos por `trace_view.read_engine_spans`, os
heartbeats seguem `session_heartbeat/1.0`.

| Cenário | O que mostra |
|---|---|
| A | Ociosa |
| B | Engenharia paralela: Claude multi-sessão, Codex revisando, testes, GitHub |
| C | Espera por recurso: SketchUp ocupado, outros esperando com motivo e tempo |
| D | Layout Customization: Claude, Ollama, solver, Quality Harness (workflow marcado DEMONSTRAÇÃO, MC-R15) |
| E | Render V-Ray com progresso real por câmera |
| F | Falhas: rate limit, recurso indisponível, telemetria vencida, perda de heartbeat, recuperação |

Uso (evidência): `python -m agent_bar.demo_scenarios --out PASTA [--only C]` grava `<cenário>.png` (barra) e
`<cenário>_panel.png` (painel) com a GUI offscreen. Nunca lê nem escreve as configurações reais (MC-R22).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from agent_bar.activity import Activity, AgentActivity, EngineRun
from agent_bar.gpu_telemetry import ARBITER_LABEL, GpuView
from agent_bar.host_telemetry import DiskUse, HostSample
from agent_bar.models import AgentStatus, Level, Snapshot
from agent_bar.observability import Observation
from agent_bar.p2s_sessions import LockRow, P2SView
from agent_bar.queues import QueueView
from agent_bar.runs import RunsView, RunView
from agent_bar.trace_view import SCHEMA as SPAN_SCHEMA
from agent_bar.trace_view import SPANS_FILE, read_engine_spans

DEMO = "demonstração"
NAMES = {"A": "Ociosa", "B": "Engenharia paralela", "C": "Espera por recurso", "D": "Layout Customization",
         "E": "Render V-Ray por câmera", "F": "Falhas e recuperação"}
_S = 1_000_000_000


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _obs(reason: str, **counts: int) -> Observation:
    return Observation(source=DEMO, reason=f"DEMONSTRAÇÃO — cenário {reason} (fixture sintética, não é execução real)",
                       counts=dict(counts), outbox_pending=0)


def _hb(sid: str, name: str, state: Activity, now: dt.datetime, *, age_s: float = 5.0, started_min: float = 12.0,
        **kw) -> dict:
    rec = {"schema": "session_heartbeat/1.0", "session_id": sid, "name": name, "activity_state": state.name,
           "ts": _iso(now - dt.timedelta(seconds=age_s)), "started_at": _iso(now - dt.timedelta(minutes=started_min)),
           "goal": "DEMONSTRAÇÃO"}
    rec.update(kw)
    return rec


def _host(now_s: float, cpu: float, ram_used: float) -> HostSample:
    return HostSample(taken_s=now_s, cores=16, cpu_pct=cpu, ram_used_mib=ram_used, ram_total_mib=32768.0,
                      disks=(DiskUse("D:\\", 410_000.0, 1_000_000.0),))


def _gpu(now_s: float, temp: float, vram: float, *, taken_ago: float = 0.0, holder: str | None = None,
         waiters: int = 0) -> GpuView:
    return GpuView(ARBITER_LABEL, now_s - taken_ago, name="GPU (DEMONSTRAÇÃO)", temp_c=temp, vram_used_mib=vram,
                   vram_total_mib=16384.0, util_pct=40.0 if holder else 2.0, thermal="OK", admit_new_heavy=True,
                   holder=holder, waiters=waiters)


def _agents(level_gh: Level = Level.GREEN) -> tuple[AgentStatus, AgentStatus, AgentStatus, AgentStatus]:
    return (AgentStatus("Claude", Level.GREEN, "Conectado", "DEMONSTRAÇÃO"),
            AgentStatus("GitHub", level_gh, "Conectado" if level_gh is Level.GREEN else "Limite de API", "DEMONSTRAÇÃO"),
            AgentStatus("Ollama", Level.GREEN, "Conectado", "DEMONSTRAÇÃO"),
            AgentStatus("Codex", Level.YELLOW, "Sessao viva", "DEMONSTRAÇÃO"))


def _snap(now: dt.datetime, key: str, *, obs: Observation, activity: dict, heartbeats: dict, locks=(), engines=(),
          host=None, gpu=None, queues=None, runs=None, gh_level: Level = Level.GREEN) -> Snapshot:
    claude, github, ollama, codex = _agents(gh_level)
    return Snapshot(at=now.isoformat(), claude=claude, github=github, observation=obs, ollama=ollama, codex=codex,
                    p2s=P2SView(root=f"DEMONSTRAÇÃO {key}", locks=list(locks)), activity=activity,
                    heartbeats=heartbeats, engines=list(engines), host=host, gpu=gpu, queues=queues,
                    runs=runs or RunsView("sem_fonte", "DEMONSTRAÇÃO: sem execuções do motor"))


def scenario_a(now: dt.datetime, now_s: float, _tmp: Path) -> Snapshot:
    idle = AgentActivity(Activity.IDLE, at=now.timestamp(), lines=["DEMONSTRAÇÃO"])
    return _snap(now, "A", obs=_obs("A", DONE=12), activity={"Claude": idle, "GitHub": idle, "Ollama": idle, "Codex": idle},
                 heartbeats={}, host=_host(now_s, 6.0, 9000.0), gpu=_gpu(now_s, 41.0, 900.0),
                 queues=QueueView(DEMO, "DEMONSTRAÇÃO", 0, 0, 0, 0, {"available": True, "lease": None, "hold": None,
                                                                     "waiters": [], "oom_cool_off": []}))


def scenario_b(now: dt.datetime, now_s: float, _tmp: Path) -> Snapshot:
    t = now.timestamp()
    hbs = {
        "demo-b-api": _hb("demo-b-api", "API", Activity.RUNNING, now, agents=["claude"], model="modelo-demo",
                          current_task="implementar endpoint (DEMONSTRAÇÃO)", current_stage="testes"),
        "demo-b-ui": _hb("demo-b-ui", "UI", Activity.RUNNING, now, started_min=30, agents=["claude"], model="modelo-demo",
                         current_task="ajustar painel (DEMONSTRAÇÃO)"),
        "demo-b-review": _hb("demo-b-review", "Revisão", Activity.BACKGROUND_RUNNING, now, agents=["codex"],
                             current_task="revisar PR (DEMONSTRAÇÃO)"),
        "demo-b-tests": _hb("demo-b-tests", "Testes", Activity.RUNNING, now, started_min=4, agents=["claude"],
                            current_task="suíte inteira (DEMONSTRAÇÃO)", progress_current=812, progress_total=2210,
                            progress_unit="testes"),
    }
    act = {"Claude": AgentActivity(Activity.RUNNING, running=3, at=t, last_heartbeat=t, lines=["DEMONSTRAÇÃO"]),
           "GitHub": AgentActivity(Activity.RUNNING, running=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "Codex": AgentActivity(Activity.BACKGROUND_RUNNING, background=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "Ollama": AgentActivity(Activity.IDLE, at=t, lines=["DEMONSTRAÇÃO"])}
    eng = [EngineRun("tests", "Testes Python", 4242, t - 240)]
    return _snap(now, "B", obs=_obs("B", PENDING=2, RUNNING=3, DONE=40), activity=act, heartbeats=hbs, engines=eng,
                 host=_host(now_s, 62.0, 21000.0), gpu=_gpu(now_s, 47.0, 1200.0),
                 queues=QueueView(DEMO, "DEMONSTRAÇÃO", 2, 3, 0, 1, None))


def scenario_c(now: dt.datetime, now_s: float, _tmp: Path) -> Snapshot:
    t = now.timestamp()
    hbs = {
        "demo-c-build": _hb("demo-c-build", "Build SKP", Activity.RUNNING, now, agents=["claude"],
                            current_task="construir modelo (DEMONSTRAÇÃO)", resource_claims=["sketchup"]),
        "demo-c-wait1": _hb("demo-c-wait1", "Cozinha", Activity.WAITING_RESOURCE, now, started_min=9, agents=["claude"],
                            blocked_reason="SketchUp ocupado por Build SKP há 7 min (DEMONSTRAÇÃO)"),
        "demo-c-wait2": _hb("demo-c-wait2", "Banho", Activity.WAITING_RESOURCE, now, started_min=3, agents=["claude"],
                            blocked_reason="aguardando lock sketchup.lock (DEMONSTRAÇÃO)"),
    }
    act = {"Claude": AgentActivity(Activity.RUNNING, running=1, waiting=2, at=t, lines=["DEMONSTRAÇÃO"]),
           "GitHub": AgentActivity(Activity.IDLE, at=t, lines=["DEMONSTRAÇÃO"])}
    locks = [LockRow("sketchup.lock", "Build SKP (DEMONSTRAÇÃO)", now - dt.timedelta(minutes=7))]
    eng = [EngineRun("sketchup", "SketchUp", 5150, t - 420)]
    q = QueueView(DEMO, "DEMONSTRAÇÃO", 2, 1, 0, 0, {
        "available": True, "lease": None, "hold": None, "oom_cool_off": [],
        "waiters": [{"owner": "demo-c-wait1", "workload": "vray_gpu", "reason": "SKETCHUP_BUSY", "queued_s": 420.0}]})
    return _snap(now, "C", obs=_obs("C", PENDING=2, RUNNING=1), activity=act, heartbeats=hbs, locks=locks, engines=eng,
                 host=_host(now_s, 35.0, 18000.0), gpu=_gpu(now_s, 44.0, 1500.0, waiters=1), queues=q)


def scenario_d(now: dt.datetime, now_s: float, _tmp: Path) -> Snapshot:
    t = now.timestamp()
    hbs = {"demo-d-layout": _hb("demo-d-layout", "Layout Customization", Activity.RUNNING, now, started_min=18,
                                agents=["claude", "ollama"], model="modelo-local-demo",
                                current_task="Layout Customization — fixture DEMONSTRAÇÃO (MC-R15)",
                                current_stage="4/10 solver de layout", progress_current=4, progress_total=10,
                                progress_unit="etapas declaradas"),
           "demo-d-qh": _hb("demo-d-qh", "Quality Harness", Activity.WAITING_DEPENDENCY, now, agents=["claude"],
                            blocked_reason="aguarda o solver (DEMONSTRAÇÃO)", depends_on=["demo-d-layout"])}
    act = {"Claude": AgentActivity(Activity.RUNNING, running=1, waiting=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "Ollama": AgentActivity(Activity.RUNNING, running=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "GitHub": AgentActivity(Activity.IDLE, at=t, lines=["DEMONSTRAÇÃO"])}
    eng = [EngineRun("ollama", "Ollama (modelo carregado)", 6001, t - 900)]
    q = QueueView(DEMO, "DEMONSTRAÇÃO", 1, 1, 0, 0, {
        "available": True, "hold": None, "waiters": [], "oom_cool_off": [],
        "lease": {"owner": "demo-d-layout", "workload": "ollama", "vram_mib": 5200.0, "held_s": 600.0}})
    return _snap(now, "D", obs=_obs("D", PENDING=1, RUNNING=1), activity=act, heartbeats=hbs, engines=eng,
                 host=_host(now_s, 48.0, 20000.0), gpu=_gpu(now_s, 63.0, 6400.0, holder="demo-d-layout"), queues=q)


def _render_spans(run_dir: Path, now: dt.datetime, total: int = 8, done: int = 5, mode: str = "gpu") -> list:
    """Grava um spans.jsonl sintético e devolve o que o LEITOR REAL entende dele (nenhum span inventado na UI)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    t0 = now - dt.timedelta(seconds=60 * done + 30)
    lines = []

    def ev(kind, sid, name, start, end=None, **kw):
        r = {"schema": SPAN_SCHEMA, "event": kind, "span_id": sid, "trace_id": "demo-e", "name": name,
             "start_ts": _iso(start), **kw}
        if end is not None:
            r.update(end_ts=_iso(end), outcome="ok")
        lines.append(json.dumps(r))

    ev("span_started", "build", "skp build", t0, stage="build")
    ev("span_finished", "build", "skp build", t0, t0 + dt.timedelta(seconds=25), stage="build")
    for i in range(done + 1):
        a = t0 + dt.timedelta(seconds=30 + 60 * i)
        cam = f"cam{i + 1:02d}"
        meta = {"stage": "render", "camera": cam, "vray_mode": mode, "unit_index": i + 1, "unit_total": total,
                "parent_span_id": "build"}
        ev("span_started", f"r{i}", f"render {cam}", a, **meta)
        if i < done:
            ev("span_finished", f"r{i}", f"render {cam}", a, a + dt.timedelta(seconds=55), **meta)
    (run_dir / SPANS_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return read_engine_spans(run_dir)


def scenario_e(now: dt.datetime, now_s: float, tmp: Path) -> Snapshot:
    t = now.timestamp()
    run_dir = tmp / "demo-e-run"
    run = RunView("demo-e-run (DEMONSTRAÇÃO)", "SEM_MANIFESTO", run_dir, started_at=_iso(now - dt.timedelta(minutes=6)),
                  spans=_render_spans(run_dir, now), problems=["DEMONSTRAÇÃO: fixture sintética"])
    hbs = {"demo-e-render": _hb("demo-e-render", "Render", Activity.RUNNING, now, started_min=6, agents=["claude"],
                                current_task="render por câmera (DEMONSTRAÇÃO)", progress_current=5, progress_total=8,
                                progress_unit="câmeras")}
    act = {"Claude": AgentActivity(Activity.BACKGROUND_RUNNING, background=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "GitHub": AgentActivity(Activity.IDLE, at=t, lines=["DEMONSTRAÇÃO"])}
    eng = [EngineRun("vray", "V-Ray", 7007, t - 330)]
    q = QueueView(DEMO, "DEMONSTRAÇÃO", 0, 1, 0, 0, {
        "available": True, "hold": None, "waiters": [], "oom_cool_off": [],
        "lease": {"owner": "demo-e-render", "workload": "vray_gpu", "vram_mib": 9000.0, "held_s": 330.0}})
    return _snap(now, "E", obs=_obs("E", RUNNING=1), activity=act, heartbeats=hbs, engines=eng,
                 host=_host(now_s, 22.0, 15000.0), gpu=_gpu(now_s, 71.0, 9800.0, holder="demo-e-render"), queues=q,
                 runs=RunsView("lido", "DEMONSTRAÇÃO", str(tmp), [run]))


def scenario_f(now: dt.datetime, now_s: float, _tmp: Path) -> Snapshot:
    t = now.timestamp()
    hbs = {
        "demo-f-rate": _hb("demo-f-rate", "Rate limit", Activity.RATE_LIMITED, now, agents=["claude"],
                           blocked_reason="limite de API do provedor; nova tentativa em 4 min (DEMONSTRAÇÃO)"),
        "demo-f-res": _hb("demo-f-res", "Sem recurso", Activity.FAILED, now, agents=["claude"],
                          blocked_reason="SketchUp indisponível (DEMONSTRAÇÃO)"),
        "demo-f-lost": _hb("demo-f-lost", "Heartbeat perdido", Activity.RUNNING, now, age_s=900.0, agents=["codex"],
                           current_task="última notícia há 15 min (DEMONSTRAÇÃO)"),
        "demo-f-back": _hb("demo-f-back", "Recuperada", Activity.RUNNING, now, agents=["claude"],
                           current_task="retomada após falha (DEMONSTRAÇÃO)", current_stage="tentativa 2 de 3"),
    }
    act = {"Claude": AgentActivity(Activity.RATE_LIMITED, running=1, waiting=1, at=t, lines=["DEMONSTRAÇÃO"]),
           "GitHub": AgentActivity(Activity.FAILED, at=t, lines=["DEMONSTRAÇÃO: limite de API"]),
           "Codex": AgentActivity(Activity.STALE, at=t - 900, lines=["DEMONSTRAÇÃO: leitura vencida"])}
    q = QueueView(DEMO, "DEMONSTRAÇÃO", 3, 1, 2, 1, {"available": False, "reason": "árbitro sem resposta (DEMONSTRAÇÃO)"})
    return _snap(now, "F", obs=_obs("F", PENDING=3, RUNNING=1, DLQ=2), activity=act, heartbeats=hbs,
                 host=_host(now_s, 30.0, 17000.0), gpu=_gpu(now_s, 58.0, 3000.0, taken_ago=60.0), queues=q,
                 gh_level=Level.RED)


SCENARIOS = {"A": scenario_a, "B": scenario_b, "C": scenario_c, "D": scenario_d, "E": scenario_e, "F": scenario_f}


def build(key: str, tmp: Path, now: dt.datetime | None = None, now_s: float | None = None) -> Snapshot:
    """Snapshot do cenário `key` (A–F). `tmp` recebe os arquivos sintéticos lidos pelos leitores reais."""
    return SCENARIOS[key](now or dt.datetime.now(dt.timezone.utc), time.monotonic() if now_s is None else now_s, Path(tmp))


def capture(out: Path, only: str | None = None) -> list[Path]:
    """Grava a barra e o painel de cada cenário (GUI offscreen). Configurações num arquivo temporário (MC-R22)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    from agent_bar import geometry as geo
    from agent_bar import settings as cfg
    from agent_bar import window as w
    from agent_bar.core import AppCore
    from agent_bar.window import Bar
    geo_saved = w.screen_bounds
    w.screen_bounds = lambda: [geo.Rect(0, 0, 2560, 1440)]                  # offscreen tem 800 px: a barra cortaria grupos
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    saved: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="p2s-demo-") as tmp:
        os.environ["AGENT_BAR_SETTINGS"] = str(Path(tmp) / "settings.json")
        settings = cfg.Settings()
        bar = Bar(settings, core=AppCore(settings, tray_available=lambda: False))
        bar.worker.snapshot.disconnect(bar.on_snapshot)                     # nada de coleta real por baixo da demonstração
        bar.worker.stop()
        for key in ([only] if only else list(SCENARIOS)):
            bar.on_snapshot(build(key, Path(tmp) / key))
            bar.show()
            bar.details.show()
            bar._sync_details()                                             # noqa: SLF001
            for _ in range(5):
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)      # cards do cenário anterior saem de fato
                app.processEvents()
            for path, widget in ((out / f"{key}.png", bar), (out / f"{key}_panel.png", bar.details)):
                widget.grab().save(str(path))
                saved.append(path)
        bar.details.close()
        bar.close()
        app.processEvents()
    w.screen_bounds = geo_saved
    return saved


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="agent_bar.demo_scenarios", description="cenários de DEMONSTRAÇÃO A–F (MC-07)")
    ap.add_argument("--out", required=True, type=Path, help="pasta dos PNG")
    ap.add_argument("--only", choices=sorted(SCENARIOS))
    a = ap.parse_args(argv)
    for p in capture(a.out, a.only):
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
