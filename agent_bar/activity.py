"""activity.py — ATIVIDADE comprovada de cada agente, separada da CONECTIVIDADE (Level).
SPEC P2S-AGENT-BAR-ACTIVITY-INDICATORS-001. So leitura de fontes que ja existem; nada aqui cria scheduler/EventStore.

Evidencias aceitas (cada uma com o seu limite):
- Claude RUNNING: transcricao `projects/*/*.jsonl` gravada nos ultimos `window_s` (o Claude grava a cada passo).
  Processo Claude aberto NAO prova execucao.
- Claude BACKGROUND_RUNNING: saida de tarefa em segundo plano (`%TEMP%/claude/*/*/tasks/*.output`) gravada na janela.
- Claude WAITING_RESOURCE: sessao P2S que declara esperar SketchUp/GPU/lock enquanto o lock esta tomado.
- GitHub RUNNING: processo `git`/`gh` vivo que NAO e filho da propria barra (a coleta da barra nao conta como trabalho).
  PR aberta NAO prova atividade.
- GitHub RATE_LIMITED / FAILED: erro da ultima leitura.
Sem fonte legivel => UNKNOWN. Leitura velha (> stale_s) => STALE. Nunca inventa estado."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Activity(str, Enum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    BACKGROUND_RUNNING = "BACKGROUND_RUNNING"
    WAITING_RESOURCE = "WAITING_RESOURCE"
    WAITING_DEPENDENCY = "WAITING_DEPENDENCY"
    RATE_LIMITED = "RATE_LIMITED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"


SPINNING = (Activity.RUNNING, Activity.BACKGROUND_RUNNING)
WAITING = (Activity.WAITING_RESOURCE, Activity.WAITING_DEPENDENCY, Activity.RATE_LIMITED)
LABEL = {Activity.IDLE: "ocioso", Activity.RUNNING: "executando", Activity.BACKGROUND_RUNNING: "segundo plano",
         Activity.WAITING_RESOURCE: "aguardando recurso", Activity.WAITING_DEPENDENCY: "aguardando dependência",
         Activity.RATE_LIMITED: "limite de API", Activity.FAILED: "falhou", Activity.UNKNOWN: "desconhecido",
         Activity.STALE: "telemetria vencida"}
WINDOW_S = 30.0
_RESOURCE = re.compile(r"sketchup|gpu|v-?ray|lock", re.I)
_GIT = re.compile(r"^(git|gh)(\.exe)?$", re.I)
_NET = re.compile(r"\b(push|fetch|pull|clone|ls-remote)\b")   # git local (status/diff/testes) nao e operacao do GitHub


@dataclass
class AgentActivity:
    state: Activity
    running: int = 0                       # tarefas realmente em execucao (o numero exibido na barra)
    background: int = 0
    waiting: int = 0
    last_heartbeat: float | None = None    # epoch da evidencia mais recente
    lines: list[str] = field(default_factory=list)   # detalhe para o tooltip (de onde veio cada numero)
    at: float = 0.0                        # quando foi medido (para STALE)
    short: str = ""                        # palavra mais precisa que o rótulo do estado ("carregado", "indeterminado")

    def word(self) -> str | None:
        """A palavra própria da leitura, enquanto ela vale (leitura vencida perde a palavra)."""
        return self.short if self.short and self.state in (Activity.IDLE, Activity.RUNNING, Activity.UNKNOWN) else None

    def aged(self, now: float, stale_s: float) -> AgentActivity:
        """Mesma leitura, marcada STALE se ficou velha (a coleta parou). Desconhecido sem palavra própria não envelhece;
        com palavra ("carregado", "indeterminado") é uma leitura, e leitura vence."""
        if self.at and now - self.at > stale_s and (self.state is not Activity.UNKNOWN or self.short):
            return AgentActivity(Activity.STALE, 0, 0, self.waiting, self.last_heartbeat,
                                 [f"última leitura há {int(now - self.at)}s", *self.lines], self.at)
        return self


def _recent(files, now: float, window_s: float) -> tuple[int, float | None]:
    n, newest = 0, None
    for f in files:
        m = f.stat().st_mtime
        newest = m if newest is None or m > newest else newest
        if now - m <= window_s:
            n += 1
    return n, newest


def claude_background_dir() -> Path:
    """Onde o Claude Code grava saidas de tarefas em segundo plano. TEMP pode estar redirecionado (ex.: para E:) enquanto o
    Claude grava no Temp do perfil; por isso tenta os dois. Nenhum existe => devolve o primeiro (o chamador marca '?')."""
    env = os.environ.get("AGENT_BAR_CLAUDE_TASKS")
    if env:
        return Path(env)
    cands = [Path(v) / "claude" for v in (os.environ.get("TEMP"), os.environ.get("TMP")) if v]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Temp" / "claude")
    return next((c for c in cands if c.is_dir()), cands[0] if cands else Path("claude"))


def claude_activity(projects: Path, tasks: Path | None = None, p2s=None, sessions_alive: int | None = None,
                    now: float | None = None, window_s: float = WINDOW_S) -> AgentActivity:
    t = time.time() if now is None else now
    if not projects.is_dir():
        return AgentActivity(Activity.UNKNOWN, lines=[f"sem transcrições legíveis em {projects}"], at=t)
    try:
        running, hb = _recent(projects.glob("*/*.jsonl"), t, window_s)
        bg: int | None = 0                                                    # tasks=None: fonte nao acompanhada
        if tasks is not None:
            if tasks.is_dir():
                bg, bhb = _recent(tasks.glob("*/*/tasks/*.output"), t, window_s)
                hb = max(x for x in (hb, bhb) if x is not None) if (hb or bhb) else None
            else:
                bg = None                                                     # pasta sumiu: desconhecido, nunca 0
    except OSError as e:
        return AgentActivity(Activity.UNKNOWN, lines=[f"leitura falhou: {e}"], at=t)
    held = {lk.name for lk in getattr(p2s, "locks", [])}
    waits = [s for s in getattr(p2s, "sessions", []) if s.waiting and s.state != "concluída" and held and _RESOURCE.search(s.waiting)]
    lines = [f"sessões abertas: {'?' if sessions_alive is None else sessions_alive}",
             f"executando agora: {running} (transcrição gravada nos últimos {int(window_s)}s)",
             f"segundo plano: {'?' if bg is None else bg}" + (f" (sem pasta {tasks})" if bg is None else ""),
             f"aguardando recurso: {len(waits)}"]
    lines += [f"  {s.name}: {s.waiting}" for s in waits[:4]]
    if held:
        lines.append("locks: " + ", ".join(f"{lk.name}={lk.holder}" for lk in p2s.locks))
    state = (Activity.RUNNING if running else Activity.BACKGROUND_RUNNING if bg
             else Activity.WAITING_RESOURCE if waits else Activity.UNKNOWN if bg is None else Activity.IDLE)
    return AgentActivity(state, running + (bg or 0), bg or 0, len(waits), hb, lines, t)


@dataclass
class EngineRun:
    """Execucao do motor visivel na tabela de processos agora (o processo e a prova; nada e inferido)."""
    kind: str                  # chave estavel: sketchup | vray | blender | ollama | tests
    label: str
    pid: int
    started: float | None      # epoch do inicio do processo (cronometro); None = desconhecido
    exe: str = ""              # caminho do executavel (o icone vem dele, local)


# (kind, rotulo, nome do processo, exige no cmdline). Ordem = ordem na barra.
ENGINE_RULES = (
    ("sketchup", "SketchUp", re.compile(r"^sketchup\.exe$", re.I), None),
    # só o renderizador: utilitários como vray_gpu_device_select.exe não são um render
    ("vray", "V-Ray", re.compile(r"^vray\.exe$|^vray\.bin$", re.I), None),
    ("blender", "Blender", re.compile(r"^blender\.exe$", re.I), None),
    ("ollama", "Ollama (modelo carregado)", re.compile(r"^ollama(\.exe)?$", re.I), re.compile(r"\brunner\b")),
    ("tests", "Testes (pytest)", re.compile(r"^(pythonw?|pytest)(\.exe)?$", re.I), None),
)


_PYTEST_M = re.compile(r"(^|\s)-m\s+pytest(\s|$)")


def runs_pytest(cmdline: str) -> bool:
    """So execucao de testes: `python -m pytest ...` ou o script/exe pytest como programa. `pip install pytest` nao conta."""
    if _PYTEST_M.search(cmdline):
        return True
    toks = [t.strip('"') for t in re.findall(r'"[^"]*"|\S+', cmdline)[:2]]
    return any(os.path.basename(t).lower() in ("pytest", "pytest.exe", "py.test", "py.test.exe") for t in toks)


def _exe_of(cmdline: str) -> str:
    c = cmdline.strip()
    if c.startswith('"'):
        return c[1:].split('"', 1)[0]
    return c.split(" ", 1)[0]


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def engine_runs(procs) -> list[EngineRun] | None:
    """Uma entrada por tipo (o processo mais antigo daquele tipo; contagem no rotulo). None = tabela indisponivel.
    Testes: so o processo pytest raiz (filhos do mesmo pytest nao duplicam)."""
    if procs is None:
        return None
    out: list[EngineRun] = []
    for kind, label, name_re, cmd_re in ENGINE_RULES:
        hits = [p for p in procs if name_re.search(p.name or "") and (cmd_re is None or cmd_re.search(p.cmdline or ""))
                and (kind != "tests" or runs_pytest(p.cmdline or ""))]
        pids = {p.pid for p in hits}
        hits = [p for p in hits if p.ppid not in pids]                       # raiz de cada arvore
        if not hits:
            continue
        first = min(hits, key=lambda p: _epoch(p.created) or float("inf"))
        lbl = label + (f" ×{len(hits)}" if len(hits) > 1 else "")
        out.append(EngineRun(kind, lbl, first.pid, _epoch(first.created), _exe_of(first.cmdline)))
    return out


def elapsed_text(seconds: float | None) -> str:
    """Cronometro curto: 42s · 3:07 · 1:02:33. None => '?' (inicio desconhecido)."""
    if seconds is None:
        return "?"
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def github_activity(procs, error: str | None, synced: str | None, queue=None, self_pid: int | None = None,
                    now: float | None = None) -> AgentActivity:
    t = time.time() if now is None else now
    me = os.getpid() if self_pid is None else self_pid
    lines = []
    if queue is not None and not (queue.error and not queue.rows):
        c = queue.counts()
        lines.append(f"PRs abertos: {len(queue.rows)} · aguardando revisão: {c.get('aguarda', 0)} · prontos p/ merge: {c.get('pronto', 0)}")
    lines.append(f"última sincronização: {synced or 'nunca'}")
    if error:
        lines.append(f"erro: {error}")
        low = error.lower()
        state = Activity.RATE_LIMITED if "rate limit" in low or "api rate" in low else Activity.FAILED
        return AgentActivity(state, lines=lines, at=t)
    if procs is None:
        return AgentActivity(Activity.UNKNOWN, lines=["tabela de processos indisponível", *lines], at=t)
    ops = [p for p in procs if p.ppid != me and _GIT.match(p.name or "")
           and (p.name.lower().startswith("gh") or _NET.search(p.cmdline))]
    merges = [p for p in ops if re.search(r"\b(merge|push|rebase)\b", p.cmdline)]
    for p in ops[:4]:
        lines.insert(0, f"operação: {' '.join(p.cmdline.split()[1:4])[:60] or p.name} (pid {p.pid})")
    if merges:
        lines.insert(0, f"merges/pushes em andamento: {len(merges)}")
    return AgentActivity(Activity.RUNNING if ops else Activity.IDLE, len(ops), lines=lines, at=t)
