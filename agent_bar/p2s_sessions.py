"""p2s_sessions.py — estado das sessoes P2S para a barra flutuante. SO LEITURA, sem segunda fonte de verdade
(SPEC P2S-OPERATIONAL-BOTTLENECK-ELIMINATION-001, OB-R20/R21): le os arquivos que as sessoes ja mantem.

- `<raiz>/sessions/<X>/CHECKPOINT.md` -> nome, estado, ultima atualizacao (mtime) e o que esta esperando.
- `<raiz>/locks/<nome>.lock` (`sessao: ...` / `inicio: ...` / `ETA: ...`) -> quem detem e ha quanto tempo.

Estado e espera saem do proprio texto do checkpoint; quando o texto nao declara, a tela diz "nao declarado" (nunca inventa).
Raiz: env `AGENT_BAR_P2S_ROOT` (padrao `E:\\Claude\\data\\runs\\m0`)."""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = r"E:\Claude\data\runs\m0"
KNOWN_LOCKS = ("sketchup.lock", "gpu.lock")
STATE_WORDS = (("DONE", "concluída"), ("CONCLU", "concluída"), ("BLOCKED", "bloqueada"), ("BLOQUEAD", "bloqueada"),
               ("AGUARD", "aguardando"), ("EM CURSO", "em curso"))
_WAIT = re.compile(r"aguard|bloquei|depende d|esperando", re.I)
_NOT_WAIT = re.compile(r"n[ãa]o bloque|sem bloque|bloqueios?:\s*(nenhum|nada|-)\s*\.?$", re.I)


@dataclass
class SessionRow:
    name: str
    title: str
    state: str                    # do texto do checkpoint, ou "não declarado"
    updated: dt.datetime          # mtime do CHECKPOINT.md (UTC)
    waiting: str | None = None    # trecho literal do checkpoint; None = não declarado


@dataclass
class LockRow:
    name: str
    holder: str
    since: dt.datetime            # `inicio:` do lock; sem ele, mtime do arquivo
    eta: str | None = None


@dataclass
class P2SView:
    root: str
    sessions: list[SessionRow] = field(default_factory=list)
    locks: list[LockRow] = field(default_factory=list)
    error: str | None = None


def root_from_env() -> Path:
    return Path(os.environ.get("AGENT_BAR_P2S_ROOT") or DEFAULT_ROOT)


def _mtime(p: Path) -> dt.datetime:
    return dt.datetime.fromtimestamp(p.stat().st_mtime, tz=dt.timezone.utc)


def _clean(line: str) -> str:
    return re.sub(r"^[\s#>*\-]+", "", line).replace("**", "").strip()


def parse_state(title: str) -> str:
    up = title.upper()
    for word, label in STATE_WORDS:
        if word in up:
            return label
    return "não declarado"


def parse_waiting(text: str) -> str | None:
    """Ultima linha que declara espera/bloqueio (checkpoints crescem para baixo). Cabecalho `## Bloqueios` -> 1a linha abaixo."""
    lines = text.splitlines()
    found = None
    for i, raw in enumerate(lines):
        line = _clean(raw)
        if not line or not _WAIT.search(line) or _NOT_WAIT.search(line):
            continue
        if raw.lstrip().startswith("#") and i > 0 and len(line) < 40:     # cabecalho de secao: usa o conteudo
            nxt = next((_clean(x) for x in lines[i + 1:] if _clean(x)), "")
            if nxt and not _NOT_WAIT.search(nxt) and not nxt.lower().startswith(("nada", "nenhum")):
                found = nxt
            continue
        if i == 0:                                                        # titulo: so o trecho de espera
            m = re.search(r"\(?((?:aguard|bloquei|depende d|esperando)[^)]*)\)?", line, re.I)
            found = m.group(1).strip() if m else line
            continue
        found = line
    return found[:160] if found else None


def read_session(d: Path) -> SessionRow | None:
    f = d / "CHECKPOINT.md"
    if not f.is_file():
        return None
    text = f.read_text(encoding="utf-8-sig", errors="replace")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    title = _clean(first)
    return SessionRow(name=d.name, title=title[:120], state=parse_state(title), updated=_mtime(f), waiting=parse_waiting(text))


def _parse_time(v: str) -> dt.datetime | None:
    v = v.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
        try:
            t = dt.datetime.strptime(v, fmt)
        except ValueError:
            continue
        return t if t.tzinfo else t.astimezone(dt.timezone.utc)   # sem fuso = hora local da maquina
    return None


def read_lock(f: Path) -> LockRow:
    kv: dict[str, str] = {}
    for ln in f.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            kv[k.strip().lower().replace("ã", "a")] = v.strip()
    holder = kv.get("sessao") or "não declarado"
    since = _parse_time(kv.get("inicio", "")) or _mtime(f)
    return LockRow(name=f.name, holder=holder[:80], since=since, eta=kv.get("eta"))


SKETCHUP_LOCK = "sketchup.lock"
_ENGINE_WORDS = {"sketchup": "SketchUp aberto", "vray": "V-Ray rodando"}
_LOCK_ENGINES = {SKETCHUP_LOCK: ("sketchup", "vray"), "gpu.lock": ("vray",)}     # quem deveria declarar cada lock


def undeclared_lock(view: P2SView, engines, lock: str) -> str | None:
    """Processo que usa o recurso vivo sem o lock: os dois fatos numa frase; None = não há conflito (ou há lock).
    `engines` = activity.EngineRun vivos agora; None = tabela de processos não lida, e aí "livre" também não se afirma.
    O modo do V-Ray (CPU ou GPU) não é afirmado: o nome do processo não o prova."""
    kinds = _LOCK_ENGINES.get(lock)
    if kinds is None or any(lk.name == lock for lk in view.locks):
        return None
    if engines is None:
        return "sem lock declarado · processos não lidos"
    alive = [f"{_ENGINE_WORDS[e.kind]}, PID {e.pid}" for e in engines if e.kind in kinds]
    return " · ".join(["sem lock declarado", *alive]) if alive else None


def undeclared_sketchup(view: P2SView, engines) -> str | None:
    return undeclared_lock(view, engines, SKETCHUP_LOCK)


def collect_p2s(root: Path | None = None) -> P2SView:
    r = root or root_from_env()
    view = P2SView(root=str(r))
    sdir = r / "sessions"
    if not sdir.is_dir():
        view.error = f"sem pasta de sessões em {sdir}"
        return view
    try:
        rows = [read_session(d) for d in sorted(sdir.iterdir()) if d.is_dir()]
        view.sessions = sorted((x for x in rows if x), key=lambda x: x.updated, reverse=True)
        ldir = r / "locks"
        if ldir.is_dir():
            view.locks = [read_lock(f) for f in sorted(ldir.glob("*.lock"))]
    except OSError as e:
        view.error = f"leitura falhou: {e}"
    return view
