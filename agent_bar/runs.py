"""runs.py — execucoes do motor novo lidas de `runs/<run_id>/` (S00-02: C3 manifest, C4 geometry_report, C5 validation_report, C10 layout).

Somente leitura: nunca cria pasta nem arquivo. Evidencia so conta quando o arquivo existe DENTRO da pasta da execucao e o sha256
bate com o manifest. Qualquer falta vira um item em `problems`, mostrado na UI ("sem evidencia"), nunca um sucesso presumido.
O veredito visual e sempre do humano: `visual_verdict` diferente de PENDING_HUMAN e sinalizado.

Um run de RENDER (C13) publica `render_manifest.json` + `render_report.json`. Sem manifesto (o motor só o grava no fim), a
execução é EM_ANDAMENTO apenas com um span aberto E uma prova de vida: spans.jsonl recente, ou `vray.exe`/`SketchUp.exe` com a
pasta dela na linha de comando (um frame de V-Ray CPU passa minutos sem gravar nada).

O benchmark Claude | Qwen | Llama tem leitor proprio: `agent_bar/benchmark.py`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from agent_bar.trace_view import CLOCK_SKEW_S, SPANS_FILE, STALE_S, read_engine_spans

SUPPORTED_MAJOR = "1"
RENDER_MAJOR = "1"                                    # C13: render_manifest.json e render_report.json
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_REQUIRED = ("run_id", "started_at", "engine", "artifacts", "status")
_RENDER_REQUIRED = ("run_id", "started_at", "engine", "outputs", "status")
MAX_HASH_BYTES = 512 * 1024 * 1024                    # .skp grande ainda cabe; acima disso nao confere (diz isso)
RUNNING = "EM_ANDAMENTO"
_ENGINE_PROCESS = re.compile(r"^(vray|sketchup)(\.exe)?$", re.IGNORECASE)


@dataclass(frozen=True)
class ArtifactCheck:
    role: str
    path: str
    ok: bool
    note: str = ""


@dataclass(frozen=True)
class Step:
    name: str
    status: str
    elapsed_s: float | None


GEOMETRY_MAJORS = ("1", "2")             # C4 v1 (evidencias antigas) e v2 (walls.footprint + continuity); versao da SPEC no contracts.lock


@dataclass(frozen=True)
class Continuity:
    """Resumo do `continuity` do geometry_report v2: so contagens do proprio relatorio, nada estimado."""
    solids: int                  # grupos de parede (1 = paredes continuas num solido)
    non_manifold: int            # grupos com manifold = false
    seams: int                   # coplanar_seam_edges somados + cross_group_seams
    internal_faces: int
    overlaps: int

    @property
    def continuous(self) -> bool:
        return self.solids == 1 and not (self.non_manifold or self.seams or self.internal_faces or self.overlaps)


def continuity_of(raw: object) -> Continuity | None:
    if not isinstance(raw, dict) or not all(isinstance(raw.get(k), list) for k in
                                            ("wall_groups", "internal_faces", "cross_group_seams", "overlapping_groups")):
        return None
    groups = [g for g in raw["wall_groups"] if isinstance(g, dict)]
    edges = sum(g.get("coplanar_seam_edges") or 0 for g in groups if isinstance(g.get("coplanar_seam_edges"), int))
    return Continuity(len(groups), sum(1 for g in groups if g.get("manifold") is False), edges + len(raw["cross_group_seams"]),
                      len(raw["internal_faces"]), len(raw["overlapping_groups"]))


@dataclass
class RunView:
    run_id: str
    status: str
    dir: Path
    started_at: str = ""
    finished_at: str = ""
    engine_repo: str = ""
    engine_commit: str = ""
    engine_dirty: bool | None = None
    fixture_path: str = ""
    steps: list[Step] = field(default_factory=list)
    artifacts: list[ArtifactCheck] = field(default_factory=list)
    verdict: str | None = None                       # PASS | FAIL | BLOCKED do validation_report (None = sem relatorio valido)
    visual_verdict: str | None = None
    reopened: bool | None = None
    preview_path: Path | None = None
    report_paths: dict[str, Path] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)      # checks do validation_report com pass=false
    geometry_version: str | None = None                         # schema_version do geometry_report lido
    continuity: Continuity | None = None                        # so no C4 v2; v1 = "nao medida"
    plan_override: bool | None = None                           # execucao com plano forcado (ex.: erro de planner injetado)
    spans: list = field(default_factory=list)                   # spans.jsonl do motor (MC-12), lido no worker; vazio = nao medido
    root: str = ""                                              # pasta configurada de onde a execucao veio
    kind: str = "build"                                         # build | render
    image_times: list[tuple[str, float]] = field(default_factory=list)   # (imagem, segundos) do render_report
    note: str = ""                                              # a prova de que a execucao esta em andamento

    @property
    def duration_s(self) -> int | None:
        a, b = _iso(self.started_at), _iso(self.finished_at)
        if not a or not b or (a.tzinfo is None) != (b.tzinfo is None):      # um com fuso e outro sem: desconhecida
            return None
        return int((b - a).total_seconds())


@dataclass
class RunsView:
    state: str                                       # sem_fonte | sem_dados | lido
    reason: str
    source_dir: str = ""
    runs: list[RunView] = field(default_factory=list)


def _iso(text: object) -> dt.datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


_HASH_CACHE: dict[tuple[str, int, int], str] = {}      # (caminho, mtime_ns, tamanho) -> sha256: a coleta roda a cada poucos segundos


def _sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _HASH_CACHE:
        return _HASH_CACHE[key]
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    while len(_HASH_CACHE) >= 512:                      # sai o mais antigo; limpar tudo faria re-hashear em todo ciclo
        del _HASH_CACHE[next(iter(_HASH_CACHE))]
    _HASH_CACHE[key] = h.hexdigest()
    return _HASH_CACHE[key]


def _inside(base: Path, rel: str) -> Path | None:
    if not rel or Path(rel).is_absolute():
        return None
    try:
        target = (base / rel).resolve()
        target.relative_to(base.resolve())
    except (OSError, ValueError):
        return None
    return target


def _check_artifact(run_dir: Path, a: object) -> tuple[ArtifactCheck, Path | None]:
    if not isinstance(a, dict):
        return ArtifactCheck("?", "?", False, "entrada de artifact ilegivel"), None
    role, rel, sha = str(a.get("role") or "?"), str(a.get("path") or ""), str(a.get("sha256") or "").lower()
    target = _inside(run_dir, rel)
    if target is None:
        return ArtifactCheck(role, rel, False, "caminho fora da pasta da execucao"), None
    if not target.is_file():
        return ArtifactCheck(role, rel, False, "arquivo ausente"), None
    try:
        if target.stat().st_size > MAX_HASH_BYTES:
            return ArtifactCheck(role, rel, False, "grande demais para conferir sha256"), None
        if _sha256(target) != sha:
            return ArtifactCheck(role, rel, False, "sha256 nao confere com o manifest"), None
    except OSError as exc:
        return ArtifactCheck(role, rel, False, f"ilegivel: {type(exc).__name__}"), None
    return ArtifactCheck(role, rel, True), target


def _read_json(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


RENDER_MANIFEST = "render_manifest.json"
RENDER_REPORT = "render_report.json"
MANIFEST_NAMES = ("run_manifest.json", "manifest.json", RENDER_MANIFEST)   # o motor publica run_manifest.json; a S00-02 C3 diz manifest.json


def _manifest_path(run_dir: Path) -> Path:
    return next((run_dir / n for n in MANIFEST_NAMES if (run_dir / n).exists()), run_dir / MANIFEST_NAMES[0])


def _has_run_marker(d: Path) -> bool:
    """Execucao = manifesto publicado OU spans.jsonl (o motor so grava o manifesto no fim; render em curso so tem spans)."""
    return any((d / n).is_file() for n in (*MANIFEST_NAMES, SPANS_FILE))


def _engine_process(run_dir: Path, procs) -> object | None:
    """O `vray.exe`/`SketchUp.exe` do motor que tem a pasta ABSOLUTA desta execução na linha de comando, se houver.
    O SketchUp só conta com `-RubyStartup` (o motor sempre passa; abrir o .skp da pasta à mão não). Linha de comando
    ilegível ou com caminho relativo não prova nada."""
    needle = str(run_dir.resolve()).replace("\\", "/").lower() + "/"
    for p in procs or []:
        name, cmd = (p.name or "").lower(), (p.cmdline or "").replace("\\", "/").lower()
        if _ENGINE_PROCESS.match(name) and needle in cmd and (not name.startswith("sketchup") or "-rubystartup" in cmd):
            return p
    return None


def _unpublished(run_dir: Path, now: float, procs) -> RunView:
    """Execução sem manifesto: só os spans. "Em andamento" exige prova; na falta dela, nada é presumido."""
    spans = read_engine_spans(run_dir)
    r = RunView(run_dir.name, "SEM_MANIFESTO", run_dir, spans=spans, started_at=spans[0]["start"] if spans else "")
    if not any(not s.get("end") for s in spans):
        r.problems.append("sem manifesto e nenhum span aberto: o motor não publicou o resultado")
        return r
    proc = _engine_process(run_dir, procs)
    age = now - spans.mtime.timestamp() if spans.mtime else None
    if proc is not None:
        r.status, r.note, spans.alive = RUNNING, f"processo vivo desta execução: {proc.name} (PID {proc.pid})", True
    elif age is not None and -CLOCK_SKEW_S <= age <= STALE_S:          # data no futuro não prova nada
        # `alive`: a cascata usa o mesmo julgamento do card (o relógio da tela é outro e discordaria perto dos 120 s)
        r.status, r.note, spans.alive = RUNNING, f"arquivo recente: spans gravados há {max(0, int(age))} s", True
    else:
        r.problems.append(f"sem manifesto, nada gravado há mais de {int(STALE_S)} s e nenhum processo do motor nesta pasta: "
                          "interrompida ou sem confirmação")
    return r


def _rows(r: RunView, doc: dict, key: str) -> list[dict]:
    """`doc[key]` como lista de objetos. Outro tipo vira problema da execução, nunca exceção que apaga a tela."""
    value = doc.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        r.problems.append(f"campo {key} ilegivel (esperada uma lista)")
        return []
    return [x for x in value if isinstance(x, dict)]


def _read_verdict(r: RunView, report: dict, name: str) -> None:
    verdict = report.get("verdict")
    r.verdict = verdict if verdict in ("PASS", "FAIL", "BLOCKED") else None
    if r.verdict is None:
        r.problems.append(f"{name} com verdict invalido: {verdict!r}")
    r.failed_checks = [f"{c.get('target') or c.get('id')}: esperado {c.get('expected')}, medido {c.get('measured')}"
                       + (f" (tol {c.get('tolerance')})" if "tolerance" in c else "")
                       for c in _rows(r, report, "checks") if c.get("pass") is False]
    r.visual_verdict = str(report.get("visual_verdict")) if report.get("visual_verdict") is not None else None
    if r.visual_verdict != "PENDING_HUMAN":
        r.problems.append(f"visual_verdict = {r.visual_verdict!r}; so o humano decide (esperado PENDING_HUMAN)")


def _read_render(r: RunView, m: dict) -> None:
    """C13: imagens conferidas por sha256 contra o manifesto; veredito e tempo por imagem vêm do render_report."""
    r.kind = "render"
    spec = m.get("render_spec") if isinstance(m.get("render_spec"), dict) else {}
    r.fixture_path = str(spec.get("path") or "")
    export = m.get("export") if isinstance(m.get("export"), dict) else {}
    if isinstance(export.get("elapsed_s"), (int, float)):
        r.steps.append(Step("export", "OK", export["elapsed_s"]))
    hashes: dict[str, str] = {}
    for o in _rows(r, m, "outputs"):
        check, target = _check_artifact(r.dir, {"role": "render", "path": o.get("png"), "sha256": o.get("png_sha256")})
        r.artifacts.append(check)
        if check.ok and target is not None:
            hashes[target.name] = str(o.get("png_sha256")).lower()
            r.preview_path = r.preview_path or target
        else:
            r.problems.append(f"render ({check.path}): {check.note}")
        log = _inside(r.dir, str(o.get("log") or ""))
        if log is not None and log.is_file():
            r.report_paths.setdefault("log", log)
    if m.get("error"):
        r.problems.append(f"erro do motor: {str(m['error'])[:200]}")
    path = r.dir / RENDER_REPORT
    report = _read_json(path)
    if report is None:
        r.problems.append(f"{RENDER_REPORT} ausente ou JSON invalido: sem veredito")
        return
    r.report_paths["render_report"] = path
    version = str(report.get("schema_version") or "")
    if version.split(".")[0] != RENDER_MAJOR or report.get("report_kind") != "render":
        r.problems.append(f"{RENDER_REPORT} {version or '?'} / {report.get('report_kind')!r} não suportado (a barra lê C13 v{RENDER_MAJOR})")
        return
    if report.get("run_id") != m.get("run_id"):
        r.problems.append(f"{RENDER_REPORT} de outra execução (run_id difere do manifest)")
        return
    _read_verdict(r, report, "render_report")
    if m.get("verdict") not in (None, report.get("verdict")):
        r.problems.append(f"veredito do manifest ({m.get('verdict')}) difere do relatório ({report.get('verdict')})")
    if r.verdict == "PASS" and r.status != "OK":
        r.problems.append(f"relatório PASS numa execução com status {r.status}")
    if r.verdict == "PASS" and r.failed_checks:
        r.problems.append(f"relatório PASS com {len(r.failed_checks)} verificação(ões) reprovada(s)")
    if report.get("blocked_reason"):
        r.problems.append(f"bloqueado: {str(report['blocked_reason'])[:200]}")
    images = report.get("images")
    if images is not None and not isinstance(images, dict):
        r.problems.append("campo images ilegivel (esperado um objeto)")
    described: set[str] = set()
    for name, img in (images if isinstance(images, dict) else {}).items():
        if not isinstance(img, dict):
            r.problems.append(f"{name}: imagem ilegivel no relatório")
            continue
        if isinstance(img.get("frame_s"), (int, float)):
            r.image_times.append((str(name), float(img["frame_s"])))
        png = str(img.get("png") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if not png:                                          # câmera que não chegou a gerar imagem
            continue
        described.add(png)
        if png not in hashes:
            r.problems.append(f"{name}: imagem do relatório não confere com nenhuma do manifest")
        elif str(img.get("sha256") or "").lower() != hashes[png]:
            r.problems.append(f"{name}: sha256 do relatório difere do manifest")
    if r.verdict == "PASS" and set(hashes) - described:
        r.problems.append(f"relatório PASS não descreve {len(set(hashes) - described)} imagem(ns) do manifest")
    if r.verdict == "PASS" and not r.artifacts:
        r.problems.append("PASS sem nenhuma imagem no manifest")


_OWN_STATUS = (RUNNING, "SEM_MANIFESTO", "MANIFEST_ILEGIVEL", "MANIFEST_INCOMPATIVEL")


def read_run(run_dir: Path, *, now: float | None = None, procs=None) -> RunView:
    mpath = _manifest_path(run_dir)
    m = _read_json(mpath)
    if m is None and (run_dir / SPANS_FILE).is_file() and not mpath.exists():
        return _unpublished(run_dir, time.time() if now is None else now, procs)
    if m is None:
        return RunView(run_dir.name, "MANIFEST_ILEGIVEL", run_dir, problems=[f"{mpath.name} ausente ou JSON invalido"])
    render = mpath.name == RENDER_MANIFEST
    major = RENDER_MAJOR if render else SUPPORTED_MAJOR
    version = str(m.get("schema_version") or "")
    if version.split(".")[0] != major:
        return RunView(str(m.get("run_id") or run_dir.name), "MANIFEST_INCOMPATIVEL", run_dir,
                       problems=[f"schema_version {version or '?'} (a barra le {major}.x)"])
    status = str(m.get("status") or "?")
    r = RunView(str(m.get("run_id") or run_dir.name), "?" if status in _OWN_STATUS else status, run_dir,
                started_at=str(m.get("started_at") or ""), finished_at=str(m.get("finished_at") or ""))
    r.report_paths["manifest"] = mpath
    if status in _OWN_STATUS:                                # estados que só a barra conclui, com prova
        r.problems.append(f"manifest declara o status {status}, que um resultado publicado não pode ter")
    r.problems += [f"manifest sem o campo {k}" for k in (_RENDER_REQUIRED if render else _REQUIRED) if k not in m]
    if r.run_id != run_dir.name:
        r.problems.append(f"run_id {r.run_id} difere da pasta {run_dir.name}")
    engine = m.get("engine") if isinstance(m.get("engine"), dict) else {}
    r.engine_repo, r.engine_commit = str(engine.get("repo") or ""), str(engine.get("commit") or "")
    r.engine_dirty = engine.get("dirty") if isinstance(engine.get("dirty"), bool) else None
    if not _SHA_RE.match(r.engine_commit):
        r.problems.append("engine.commit nao e um SHA completo: execucao sem HEAD exato")
    if r.engine_dirty:
        r.problems.append("motor com arvore suja (dirty): o HEAD nao descreve o codigo que rodou")
    if render:
        _read_render(r, m)
        return r
    r.plan_override = m.get("plan_override") if isinstance(m.get("plan_override"), bool) else None
    fixture = m.get("fixture") if isinstance(m.get("fixture"), dict) else {}
    r.fixture_path = str(fixture.get("path") or "")
    r.steps = [Step(str(s.get("name") or "?"), str(s.get("status") or "?"), s.get("elapsed_s") if isinstance(s.get("elapsed_s"), (int, float)) else None)
               for s in _rows(r, m, "steps")]
    found: dict[str, Path] = {}
    artifacts = m.get("artifacts")
    if artifacts is not None and not isinstance(artifacts, list):
        r.problems.append("campo artifacts ilegivel (esperada uma lista)")
        artifacts = []
    for a in artifacts or []:
        check, target = _check_artifact(run_dir, a)
        r.artifacts.append(check)
        if check.ok and target is not None:
            found.setdefault(check.role, target)
        else:
            r.problems.append(f"{check.role} ({check.path}): {check.note}")
    for role in ("geometry_report", "validation_report", "preview"):
        if role not in found and not any(c.role == role for c in r.artifacts):
            r.problems.append(f"{role}: ausente do manifest (sem evidencia)")
    if "preview" in found:
        r.preview_path = found["preview"]
    for role in ("geometry_report", "validation_report", "skp", "log"):
        if role in found:
            r.report_paths[role] = found[role]
    g = _read_json(found["geometry_report"]) if "geometry_report" in found else None
    if g is not None:
        r.geometry_version = str(g.get("schema_version") or "")
        major = r.geometry_version.split(".")[0]
        if major not in GEOMETRY_MAJORS:
            r.problems.append(f"geometry_report schema_version {r.geometry_version or '?'} não suportado (a barra lê C4 v1 e v2)")
        elif major == "2":
            r.continuity = continuity_of(g.get("continuity"))
            if r.continuity is None:
                r.problems.append("geometry_report v2 sem continuity válido (C4 v2 exige wall_groups, internal_faces, "
                                  "cross_group_seams, overlapping_groups)")
        r.reopened = g.get("reopened") if isinstance(g.get("reopened"), bool) else None
        if r.reopened is not True:
            r.problems.append("geometry_report sem reopened=true: medicao invalida (C4)")
    v = _read_json(found["validation_report"]) if "validation_report" in found else None
    if v is not None:
        _read_verdict(r, v, "validation_report")
    return r


def runs_dirs_from_env() -> list[Path]:
    """`AGENT_BAR_RUNS_DIR`: uma ou várias raízes separadas por `;` (como `AGENT_BAR_DESIGN_ROOTS`). Ex.: a pasta de evidências e a
    `runs/` do motor, onde `render_room` grava por padrão. Nenhum caminho é presumido pelo código."""
    return [Path(p.strip()) for p in os.environ.get("AGENT_BAR_RUNS_DIR", "").split(";") if p.strip()]


def _run_dirs(root: Path) -> list[Path]:
    """runs/<run_id>/ (C10) ou artifacts/<room>/<run_id>/ (motor): até 2 níveis."""
    dirs = []
    for d in root.iterdir():
        if not d.is_dir():
            continue
        if _has_run_marker(d):
            dirs.append(d)
        else:
            dirs += [e for e in d.iterdir() if e.is_dir() and _has_run_marker(e)]
    return dirs


def _epoch(text: object) -> float:
    t = _iso(text)
    if t is None:
        return 0.0
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


def _unreadable(run_dir: Path, exc: Exception) -> RunView:
    return RunView(run_dir.name, "MANIFEST_ILEGIVEL", run_dir, problems=[f"leitura falhou: {type(exc).__name__}"])


def _first_start(spans_file: Path) -> float:
    """Início da execução pela primeira linha dos spans (leitura limitada). 0.0 = não deu para saber."""
    try:
        with spans_file.open(encoding="utf-8", errors="replace") as f:
            record = json.loads(f.readline(65_536))
        return _epoch(record.get("start_ts"))
    except (OSError, ValueError, AttributeError, RecursionError):
        return 0.0


def _peek(run_dir: Path, now: float, procs) -> tuple[bool, float, str]:
    """Chave de ordem BARATA, sem conferir sha256: (em andamento, início, pasta). Só quem entra na lista é lido por inteiro.
    Uma execução interrompida não está em andamento: volta para a ordem de data."""
    try:
        mpath = _manifest_path(run_dir)
        if mpath.exists():
            return (False, _epoch((_read_json(mpath) or {}).get("started_at")), run_dir.name)
        spans_file = run_dir / SPANS_FILE
        touched = spans_file.stat().st_mtime
        if not -CLOCK_SKEW_S <= now - touched <= STALE_S and _engine_process(run_dir, procs) is None:
            return (False, _first_start(spans_file) or touched, run_dir.name)   # parada: sem reler o arquivo inteiro
        r = _unpublished(run_dir, now, procs)
        return (r.status == RUNNING, _epoch(r.started_at) or touched, run_dir.name)
    except Exception:                                        # a leitura completa dira o motivo
        return (False, 0.0, run_dir.name)


def per_root(runs: Sequence[RunView], n: int) -> list[RunView]:
    """As `n` primeiras de CADA pasta, na ordem da lista: uma pasta com execuções mais novas não tira as de outra da tela."""
    count: dict[str, int] = {}
    out = []
    for r in runs:
        count[r.root] = count.get(r.root, 0) + 1
        if count[r.root] <= n:
            out.append(r)
    return out


def collect_runs(roots: Path | Sequence[Path] | None, limit: int = 10, *, now: float | None = None, procs=None) -> RunsView:
    """Até `limit` execuções POR raiz (uma raiz nova nunca empurra para fora o que já era lido de outra), ordenadas juntas."""
    roots = [roots] if isinstance(roots, Path) else list(roots or [])
    if not roots:
        return RunsView("sem_fonte", "AGENT_BAR_RUNS_DIR nao configurado: nenhuma execucao do motor e exibida")
    now = time.time() if now is None else now
    source = "; ".join(str(r) for r in roots)
    counted: set[Path] = set()
    listed: set[Path] = set()                                        # raizes sobrepostas: cada execucao uma vez
    chosen: list[tuple[tuple[bool, float, str], str, Path]] = []
    problems: list[str] = []
    empty: list[str] = []
    for root in roots:
        if not root.is_dir():
            problems.append(f"pasta de execucoes nao existe: {root}")
            continue
        try:
            found = {d.resolve(): d for d in _run_dirs(root)}
        except OSError as exc:
            problems.append(f"pasta de execucoes ilegivel: {root} ({type(exc).__name__})")
            continue
        if not found:
            empty.append(str(root))
        counted.update(found)
        keyed = sorted(((_peek(d, now, procs), key, d) for key, d in found.items() if key not in listed), reverse=True)
        for peek, key, d in keyed[:limit]:
            listed.add(key)
            chosen.append((peek, str(root), d))
    if empty:
        problems.append(f"nenhuma execucao com manifesto ou spans.jsonl em {'; '.join(empty)}")
    if not chosen:
        return RunsView("sem_dados", "; ".join(problems), source)
    shown = []
    for _peeked, root_name, d in sorted(chosen, key=lambda c: c[0], reverse=True):
        try:
            r = read_run(d, now=now, procs=procs)
            if not r.spans:                                  # spans so das execucoes listadas (no worker, nunca na GUI)
                r.spans = read_engine_spans(r.dir)
        except Exception as exc:                             # um arquivo ruim nunca para a coleta inteira
            r = _unreadable(d, exc)
        r.root = root_name
        shown.append(r)
    found_read = f"{len(counted)} execucao(oes) encontrada(s), {len(shown)} lida(s) (até {limit} por pasta) em {source}"
    reason = " · ".join([found_read, *problems])
    return RunsView("lido", reason, source, shown)
