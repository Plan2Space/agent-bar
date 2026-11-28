"""run_check.py — conferir um run com o PDF da planta (pedido do Felipe, 2026-11-28: "pra gente ter certeza que o motor
tá calculando tudo corretamente de acordo com o PDF da planta"). Somente leitura; sem Qt.

Para o .skp de um run:
- **Vistas**: 3D (a prévia do run), De cima (`views/top.png`) e PDF (`views/pdf_x_skp.png`, o PDF original com o modelo
  sobreposto). Valem as cópias do MESMO run em outras pastas (o motor tem os relatórios; a evidência tem as vistas). Sem o
  arquivo, a vista fica indisponível com o motivo.
- **Medido**: as cotas e aberturas do `validation_report.json` (PDF esperado × SketchUp reaberto medido, desvio,
  PASS/FAIL), como o motor gravou.
- **Para conferir**, na ordem do coordenador: (1) paredes de drywall (`origin` com "(DRYWALL", a mesma regra do
  overlay_run.py) lidas do `inputs/plan.json` do run, senão do `decision_registry.json` do run; nunca do fixture do repo,
  que pode ter mudado; (2) checks que falharam; (3) avisos do `functional_report.json`; (4) a contagem do
  `decision_registry.json`, com as suposições como número, não item por item.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from agent_bar.cockpit import latest_designs as L

MEASURED_PREFIXES = ("wall.", "walls.", "opening.", "openings.", "floor.", "floors.")
DRYWALL = "(DRYWALL"
_DRYWALL_ID = re.compile(r"walls?\s+(\S+)\s+\(DRYWALL", re.IGNORECASE)
STATE_WORDS = {"PDF_MEASURED": "medidos no PDF", "LEGACY_VERIFIED": "conferidos no legado",
               "HUMAN_APPROVED": "aprovados pelo Felipe", "DERIVED": "derivados", "UNKNOWN": "de origem desconhecida"}


@dataclass(frozen=True)
class View:
    path: Path | None
    why: str = ""


@dataclass(frozen=True)
class Row:
    id: str
    expected: str
    measured: str
    deviation: str
    tolerance: str
    ok: bool
    name: str = ""                                                           # nome para humano ("" = linha técnica)
    origin: str = ""                                                         # "do PDF", "assumido"… (decision_registry)
    exp_m: float | None = None                                               # em metros, para a tabela legível
    meas_m: float | None = None


OPENING_WORD = {"door": "Porta", "window": "Janela"}
OPENING_PART = {"width": "largura", "top": "altura", "sill": "peitoril"}
ORIGIN_WORD = {"PDF_MEASURED": "do PDF", "COORDINATOR_ASSUMPTION": "assumido", "HUMAN_APPROVED": "aprovado pelo Felipe",
               "LEGACY_VERIFIED": "do legado", "DERIVED": "derivado", "UNKNOWN": "origem desconhecida"}
_OPENING_ID = re.compile(r"^opening\.(door|window)_(\w+)\.(\w+)$")
_WALL_ID = re.compile(r"^wall\.(w\d+)\.(\w+)$")


def opening_names(ids: Iterable[str]) -> dict[str, str]:
    """Nome de cada abertura do plano, sem o id: as portas numeradas na ordem do id ("Porta 1", "Porta 2"); um tipo
    só com uma abertura fica sem número ("Janela"). O run não guarda "porta de entrada"/"porta do banho"."""
    found: dict[str, str] = {}
    for cid in ids:
        m = _OPENING_ID.match(cid)
        if m:
            found[m.group(2)] = m.group(1)
    out: dict[str, str] = {}
    for kind in sorted(set(found.values())):
        same = sorted(oid for oid, k in found.items() if k == kind)
        for n, oid in enumerate(same, 1):
            out[oid] = OPENING_WORD[kind] if len(same) == 1 else f"{OPENING_WORD[kind]} {n}"
    return out


def human_name(cid: str, names: dict[str, str] | None = None) -> str:
    """O nome que o Felipe entende, só para as linhas em metros (o resto é técnico): área, espessura e altura de
    parede, largura/altura/peitoril de porta e janela. Abertura: pelo nome de `opening_names` (o id fica na dica)."""
    if cid.startswith("floor.") and cid.endswith(".area"):
        return "Área do piso"
    if cid == "walls.height":
        return "Paredes · altura"
    m = _WALL_ID.match(cid)
    if m and m.group(2) == "thickness":
        return f"Parede {m.group(1)} · espessura"
    m = _OPENING_ID.match(cid)
    if m and m.group(3) in OPENING_PART:
        name = (names or opening_names([cid])).get(m.group(2), OPENING_WORD[m.group(1)])
        return f"{name} · {OPENING_PART[m.group(3)]}"
    return ""


def _origins(dirs: list[Path]) -> dict[str, str]:
    """De onde veio o valor ESPERADO de cada check, segundo o decision_registry do run (só o que ele diz):
    - /walls/k/origin -> wall.w{k:02d}.* (o motor numera as paredes do plano assim: extract/normalize.py);
    - /openings/k/origin "opening oNNN ... width wall to wall" -> só a LARGURA dessa abertura;
    - /rooms/0/origin -> a área do piso."""
    registry = _first(dirs, "decision_registry.json")
    out: dict[str, str] = {}
    entries = [e for e in ((_read(registry) or {}).get("entries") or [] if registry is not None else [])
               if isinstance(e, dict) and "/plans/" in "/" + str(e.get("file", ""))]
    index_to_oid: dict[str, str] = {}                                        # /openings/k -> oNNN (da origem dela)
    for e in entries:
        m = re.fullmatch(r"/openings/(\d+)/origin", str(e.get("pointer", "")))
        oid = re.search(r"opening (o\d+)\b", str(e.get("origin", "")))
        if m and oid:
            index_to_oid[m.group(1)] = oid.group(1)
    for e in entries:
        ptr, state, origin = str(e.get("pointer", "")), str(e.get("state", "")), str(e.get("origin", ""))
        m = re.fullmatch(r"/walls/(\d+)/origin", ptr)
        if m:
            out[f"wall.w{int(m.group(1)):02d}"] = state
        m = re.fullmatch(r"/openings/\d+/origin", ptr) and re.search(r"opening (o\d+)\b.*width", origin)
        if m:
            out[f"opening:{m.group(1)}.width"] = state
        m = re.fullmatch(r"/openings/(\d+)/(height|sill)/origin", ptr)    # revisão do #240: só com ponteiro próprio
        if m and m.group(1) in index_to_oid:
            out[f"opening:{index_to_oid[m.group(1)]}.{'top' if m.group(2) == 'height' else 'sill'}"] = state
        if ptr == "/rooms/0/origin":
            out["floor.area"] = state
    return out


def _origin_of(cid: str, origins: dict[str, str]) -> str:
    m = _WALL_ID.match(cid)
    if m:
        return ORIGIN_WORD.get(origins.get(f"wall.{m.group(1)}", ""), "")
    m = _OPENING_ID.match(cid)
    if m and m.group(3) in ("width", "top", "sill"):
        return ORIGIN_WORD.get(origins.get(f"opening:{m.group(2)}.{m.group(3)}", ""), "")
    if cid.startswith("floor.") and cid.endswith(".area"):
        return ORIGIN_WORD.get(origins.get("floor.area", ""), "")
    return ""


@dataclass
class RunCheck:
    run_id: str
    dirs: list[Path] = field(default_factory=list)
    views: dict[str, View] = field(default_factory=dict)
    verdict: str = ""
    report_source: Path | None = None
    report_why: str = ""
    measured: list[Row] = field(default_factory=list)
    to_check: list[tuple[str, str]] = field(default_factory=list)
    plan: object = None                                                      # plan_dims.Plan (as cotas internas)


def _read(p: Path) -> dict | None:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def run_dirs(skp: Path, roots: Iterable[Path]) -> list[Path]:
    """A pasta do run e as cópias dele (mesmo nome de pasta) sob as raízes. Não desce dentro de um run achado."""
    run_id = skp.parent.name
    found = [skp.parent]
    seen = {os.path.normcase(str(skp.parent.resolve()))}
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, _files in os.walk(root):
            keep = []
            for d in dirnames:
                if d.lower() in L.SKIP_DIRS:
                    continue
                if d == run_id:
                    p = Path(dirpath) / d
                    key = os.path.normcase(str(p.resolve()))
                    if key not in seen:
                        seen.add(key)
                        found.append(p)
                    continue
                keep.append(d)
            dirnames[:] = keep
    return found


def _first(dirs: list[Path], rel: str) -> Path | None:
    return next((d / rel for d in dirs if (d / rel).is_file()), None)


def _manifest_path(entry) -> str:
    if isinstance(entry, str):
        return entry
    return str(entry.get("path", "")) if isinstance(entry, dict) else ""


def _find_view(dirs: list[Path], key: str) -> tuple[Path | None, str]:
    """Onde está a vista `key` ("top" / "pdf_x_skp") do run, na ordem do motor (sketchup-mcp-next#83):
    1. `run_manifest.json` → `views[key]` (o build novo grava na raiz do run; sem PDF, o motivo em `<key>_skipped`);
    2. `views_manifest.json` (vistas acrescentadas depois a um run antigo e imutável) → `views[].path`;
    3. `views/<key>.png` (o formato antigo da evidência). Devolve (caminho, "") ou (None, motivo)."""
    skipped = ""
    for d in dirs:
        views = ((_read(d / "run_manifest.json") or {}).get("views") or {})
        if isinstance(views, dict):
            rel = _manifest_path(views.get(key))
            if rel and (d / rel).is_file():
                return d / rel, ""
            skipped = skipped or str(views.get(f"{key}_skipped") or "")
    for d in dirs:
        for entry in ((_read(d / "views_manifest.json") or {}).get("views") or []):
            rel = _manifest_path(entry)
            if rel and Path(rel).stem == key and (d / rel).is_file():
                return d / rel, ""
    old = _first(dirs, f"views/{key}.png")
    if old is not None:
        return old, ""
    if skipped:
        return None, f"o motor não gerou {key}.png neste run: {skipped}"
    return None, (f"o run não tem {key}.png (nem no run_manifest.json, nem no views_manifest.json, nem em "
                  f"views/{key}.png)")


def _views(skp: Path, dirs: list[Path]) -> dict[str, View]:
    own = next((p for d in dirs for p in sorted(d.glob("preview*.png")) if p.is_file()), None)
    three_d = own or L.plant_preview(skp)
    top, top_why = _find_view(dirs, "top")
    pdf, pdf_why = _find_view(dirs, "pdf_x_skp")
    return {
        "3d": View(three_d, "" if three_d else "o run não tem prévia 3D (preview*.png)"),
        "top": View(top, top_why),
        "pdf": View(pdf, pdf_why),
    }


def _num(v) -> str:
    if isinstance(v, bool) or v is None:
        return "" if v is None else str(v)
    if isinstance(v, (int, float)):
        return f"{round(float(v), 6):g}"
    if isinstance(v, list):
        return "[" + ", ".join(_num(x) for x in v) + "]"
    return str(v)


def _deviation(exp, meas) -> str:
    if isinstance(exp, bool) or isinstance(meas, bool):
        return ""
    if isinstance(exp, (int, float)) and isinstance(meas, (int, float)):
        return _num(abs(float(meas) - float(exp)))
    if isinstance(exp, list) and isinstance(meas, list) and len(exp) == len(meas) and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in exp + meas):
        return _num(max((abs(float(a) - float(b)) for a, b in zip(meas, exp)), default=0.0))
    return ""


def _drywall(dirs: list[Path]) -> list[tuple[str, str]]:
    text = "parede {} de drywall (hachura do PDF) em volta do shaft: conferir este canto · fonte: {}"
    plan = _first(dirs, "inputs/plan.json")
    if plan is not None:
        data = _read(plan) or {}
        walls = [w for w in data.get("walls") or [] if isinstance(w, dict) and DRYWALL in str(w.get("origin", ""))]
        return [("drywall", text.format(w.get("id", "?"), "inputs/plan.json")) for w in walls]
    registry = _first(dirs, "decision_registry.json")
    if registry is not None:
        out = []
        for e in (_read(registry) or {}).get("entries") or []:
            origin = str(e.get("origin", "")) if isinstance(e, dict) else ""
            if DRYWALL in origin:
                m = _DRYWALL_ID.search(origin)
                out.append(("drywall", text.format(m.group(1) if m else e.get("pointer", "?"), "decision_registry.json")))
        return out
    return [("drywall", "paredes de drywall: não disponível (sem inputs/plan.json nem decision_registry no run)")]


def load(skp: Path, roots: Iterable[Path] | None = None) -> RunCheck:
    dirs = run_dirs(skp, roots if roots is not None else L.default_roots())
    out = RunCheck(skp.parent.name, dirs, _views(skp, dirs))
    from agent_bar.cockpit.plan_dims import load_plan
    out.plan, plan_why = load_plan(dirs)                                      # "Medidas": cotas de parede a parede
    out.views["medidas"] = View(out.plan.source if out.plan else None, plan_why)
    out.to_check += _drywall(dirs)
    report = _first(dirs, "validation_report.json")
    data = _read(report) if report is not None else None
    if data is None:
        out.report_why = "o run não tem validation_report.json: nada medido para mostrar"
    else:
        out.verdict, out.report_source = str(data.get("verdict", "")), report
        checks = {str(c.get("id")): c for c in data.get("checks") or [] if isinstance(c, dict)}
        origins = _origins(dirs)
        names = opening_names(checks)
        if out.plan is not None:                                             # "Medidas" usa os MESMOS nomes da tabela
            from dataclasses import replace as _replace

            from agent_bar.cockpit.plan_dims import number_openings
            widths = {m.group(2): (m.group(1), float(c["expected"])) for cid, c in checks.items()
                      if (m := _OPENING_ID.match(cid)) and m.group(3) == "width"
                      and isinstance(c.get("expected"), (int, float))}
            out.plan.openings[:] = [_replace(o, name="") for o in out.plan.openings]
            number_openings(out.plan.openings, names, widths)
        for cid, c in checks.items():
            if cid.startswith(MEASURED_PREFIXES):
                exp, meas = c.get("expected"), c.get("measured")
                metric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (exp, meas))
                out.measured.append(Row(cid, _num(exp), _num(meas), _deviation(exp, meas), _num(c.get("tolerance")),
                                        bool(c.get("pass")), human_name(cid, names) if metric else "",
                                        _origin_of(cid, origins), float(exp) if metric else None,
                                        float(meas) if metric else None))
        for cid in data.get("failed") or []:
            c = checks.get(str(cid), {})
            out.to_check.append(("falhou", f"{cid}: esperado {_num(c.get('expected'))}, medido {_num(c.get('measured'))}"))
    functional = _first(dirs, "functional_report.json")
    for w in ((_read(functional) or {}).get("warnings") or []) if functional is not None else []:
        out.to_check.append(("aviso", str(w)))
    registry = _first(dirs, "decision_registry.json")
    counts = ((_read(registry) or {}).get("counts") or {}) if registry is not None else {}
    if counts:
        parts = [f"{counts.get('COORDINATOR_ASSUMPTION', 0)} valores assumidos, não medidos no PDF"]
        parts += [f"{n} {STATE_WORDS[k]}" for k, n in counts.items() if k in STATE_WORDS and n]
        out.to_check.append(("registro", " · ".join(parts)))
    return out


__all__ = ["Row", "RunCheck", "View", "human_name", "load", "opening_names", "run_dirs"]
