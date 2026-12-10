"""trace_view.py — cascata (waterfall) de uma execução do motor (MISSION-CONTROL-002 MC-R29/R31/R34/R36).

Lê `spans.jsonl` da pasta da execução (somente leitura; o motor escreve) e monta o modelo da cascata: uma linha por span, o
caminho crítico, CPU × GPU do V-Ray e o tempo por câmera. Regras de honestidade:
- tempo simultâneo NÃO é somado (união de intervalos e caminho crítico sem sobreposição, `_summary`);
- ausente = desconhecido ("—"), nunca 0; `vray_mode` nunca é adivinhado;
- span sem `span_finished` é "em curso" só com prova: o arquivo gravado há até 120 s, ou um `vray.exe` (ou um
  `SketchUp.exe` lançado com `-RubyStartup`) com o caminho ABSOLUTO desta execução na linha de comando; senão é
  "sem confirmação" (não gira);
- percentis só com amostra suficiente (MIN_SAMPLES câmeras), senão diz que a amostra é insuficiente.
Todo texto vindo do arquivo é tratado como texto puro (escapado na saída HTML).
"""
from __future__ import annotations

import bisect
import datetime as dt
import html
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

SPANS_FILE = "spans.jsonl"
SCHEMA = "p2s_span/1.0"
MAX_BYTES = 2_000_000          # arquivo maior que isso é ignorado (nada de ler gigabytes)
MAX_SPANS = 500
MAX_ROWS = 40                   # linhas desenhadas por execução (o resto vira "+N")
MAX_TEXT = 80                  # texto vindo do arquivo é cortado aqui
_MODES = ("cpu", "gpu", "unknown")
STALE_S = 120.0                # última linha mais velha que isso: span aberto vira "sem confirmação"
CLOCK_SKEW_S = 60.0             # folga entre o relógio do arquivo e o da barra; mais no futuro não prova nada
MIN_SAMPLES = 5                # câmeras necessárias para falar em percentil
_OUTCOME = {"ok": "OK", "failed": "FAILED", "blocked": "CANCELLED", "interrupted": "CANCELLED"}


def _ts(v: object) -> dt.datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None and t.utcoffset() == dt.timedelta(0) else None


class SpanSet(list):
    """Lista de spans + o que o leitor sabe sobre o arquivo: quantos foram cortados e quando foi gravado pela última vez."""
    dropped: int = 0
    mtime: dt.datetime | None = None
    alive: bool = False                        # a coleta PROVOU que a execução anda (processo ou arquivo recente)


def _txt(v: object) -> str | None:
    return v.strip()[:MAX_TEXT] if isinstance(v, str) and v.strip() else None


def _pos_int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v <= 10_000 else None


def read_engine_spans(run_dir: Path) -> SpanSet:
    """Pareia span_started/span_finished por span_id. Linha inválida é ignorada (nunca reparada). Sem arquivo = lista vazia."""
    f = run_dir / SPANS_FILE
    out = SpanSet()
    try:
        if not f.is_file() or f.stat().st_size > MAX_BYTES:
            return out
        out.mtime = dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc)
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return SpanSet()
    spans: dict[str, dict[str, Any]] = {}
    for line in lines:
        try:
            r = json.loads(line)
        except (ValueError, RecursionError):                  # aninhamento absurdo estoura o parser: linha inválida
            continue
        if not isinstance(r, dict) or r.get("schema") != SCHEMA or not isinstance(r.get("span_id"), str):
            continue
        start = _ts(r.get("start_ts"))
        if start is None:
            continue
        cur = spans.setdefault(r["span_id"], {})
        cur.update(span_id=r["span_id"][:MAX_TEXT], trace_id=_txt(r.get("trace_id")) or "", parent_span_id=_txt(r.get("parent_span_id")),
                   name=_txt(r.get("name")) or _txt(r.get("stage")) or "?", stage=_txt(r.get("stage")), camera=_txt(r.get("camera")),
                   vray_mode=r.get("vray_mode") if r.get("vray_mode") in _MODES else None,        # nunca adivinhado
                   unit_total=_pos_int(r.get("unit_total")),
                   start=r["start_ts"], seen=max(cur.get("seen", start), start))
        end = _ts(r.get("end_ts"))
        if r.get("event") == "span_finished" and end is not None and end >= start:
            cur.update(end=r["end_ts"], outcome=_OUTCOME.get(str(r.get("outcome")), "UNKNOWN"), seen=max(cur["seen"], end))
    ordered = sorted(spans.values(), key=lambda s: (s["start"], s["span_id"]))
    for s in ordered:
        s.setdefault("category", "processing")
    out.extend(ordered[:MAX_SPANS])
    out.dropped = max(0, len(ordered) - MAX_SPANS)
    return out


@dataclass
class Row:
    name: str
    depth: int
    left: float                         # 0..1 da largura total
    width: float                        # 0..1 (mínimo visível aplicado só na apresentação)
    duration_s: float | None            # None = ainda sem fim comprovado
    state: str                          # ok | failed | cancelled | live | stale
    critical: bool
    camera: str | None = None
    vray_mode: str | None = None


@dataclass
class Waterfall:
    rows: list[Row] = field(default_factory=list)
    total_s: float | None = None
    critical_s: float | None = None
    by_mode: dict[str, float | None] = field(default_factory=lambda: {"cpu": None, "gpu": None, "unknown": None})
    cameras: list[tuple[str, float, str]] = field(default_factory=list)      # (câmera, segundos, modo)
    percentile_note: str = ""
    note: str = ""


def _depth(span: dict, by_id: dict[str, dict]) -> int:
    d, seen, cur = 0, {span["span_id"]}, span
    while cur.get("parent_span_id") in by_id and cur["parent_span_id"] not in seen:
        seen.add(cur["parent_span_id"])
        cur = by_id[cur["parent_span_id"]]
        d += 1
    return d


def _union(iv: list[tuple[float, float]]) -> float:
    total, end = 0.0, None
    for a, b in sorted(iv):
        if end is None or a > end:
            total, end = total + (b - a), b
        elif b > end:
            total, end = total + (b - end), b
    return total


def build_waterfall(spans: list[dict[str, Any]], now: dt.datetime, *, runtime: bool = False) -> Waterfall:
    w = Waterfall()
    if not spans:
        w.note = "sem spans: a execução não tem spans.jsonl (nada medido)"
        return w
    summ = _summary(spans)
    t0 = min(_ts(s["start"]).timestamp() for s in spans)                      # type: ignore[union-attr]
    last_seen = max([s["seen"] for s in spans] + ([spans.mtime] if getattr(spans, "mtime", None) else []))
    alive = runtime or getattr(spans, "alive", False)                          # EventStore: nao ha arquivo que "parou"
    stale_run = False if alive else not -CLOCK_SKEW_S <= (now - last_seen).total_seconds() <= STALE_S
    ends = [_ts(s["end"]).timestamp() for s in spans if s.get("end")]         # type: ignore[union-attr]
    t1 = max(ends) if ends else None
    span_s = (t1 - t0) if t1 is not None else None
    w.total_s, w.critical_s = summ["total_s"], summ["critical_path_s"]
    crit = set(summ["critical_path"])
    by_id = {s["span_id"]: s for s in spans}
    for s in sorted(spans, key=lambda x: (x["start"], _depth(x, by_id))):               # mesmo instante: o pai antes do filho
        a = _ts(s["start"]).timestamp()                                       # type: ignore[union-attr]
        if s.get("end"):
            b = _ts(s["end"]).timestamp()                                     # type: ignore[union-attr]
            state = {"OK": "ok", "FAILED": "failed", "CANCELLED": "cancelled"}.get(s.get("outcome"), "unknown")
            dur: float | None = b - a
        else:
            b, dur, state = a, None, "open" if runtime else "stale" if stale_run else "live"
        left = (a - t0) / span_s if span_s else 0.0
        width = (b - a) / span_s if span_s and dur is not None else 0.0
        w.rows.append(Row(s["name"], _depth(s, by_id), max(0.0, min(1.0, left)), max(0.0, min(1.0, width)), dur, state,
                          s["span_id"] in crit, s.get("camera"), s.get("vray_mode")))
    renders = [s for s in spans if s.get("stage") == "render" and s.get("end") and s.get("camera")]
    for mode in ("cpu", "gpu", "unknown"):
        iv = [(_ts(s["start"]).timestamp(), _ts(s["end"]).timestamp()) for s in renders if (s.get("vray_mode") or "unknown") == mode]  # type: ignore[union-attr]
        w.by_mode[mode] = _union(iv) if iv else None                          # sem render naquele modo = desconhecido, não 0
    w.cameras = [(str(s["camera"]), _ts(s["end"]).timestamp() - _ts(s["start"]).timestamp(),   # type: ignore[union-attr]
                  str(s.get("vray_mode") or "unknown")) for s in renders]
    n = len({c[0] for c in w.cameras})                                         # câmeras distintas, não renders repetidos
    w.percentile_note = ("" if n >= MIN_SAMPLES else f"percentis: amostra insuficiente ({n} de {MIN_SAMPLES} câmeras)")
    if n >= MIN_SAMPLES:
        d = sorted(c[1] for c in w.cameras)
        w.percentile_note = f"mediana {d[len(d) // 2]:.1f} s · p90 {d[min(n - 1, int(n * 0.9))]:.1f} s (n={n})"
    if getattr(spans, "dropped", 0):
        w.note = f"{spans.dropped} span(s) além do limite de {MAX_SPANS} ficaram de fora: totais parciais"
    if summ["open_spans"]:
        w.note = (w.note + " · " if w.note else "") + (f"{len(summ['open_spans'])} span(s) sem fim: " + (
            "sem fim registrado no EventStore (em curso ou interrompido)" if runtime else
            f"sem confirmação (arquivo parado há mais de {int(STALE_S)} s)" if stale_run else "em curso") + "; fora dos totais")
    return w


_COLOR = {"ok": "rgb(61,220,132)", "failed": "rgb(255,107,109)", "cancelled": "rgb(255,194,51)", "unknown": "rgb(154,165,181)", "live": "rgb(143,180,255)", "open": "rgb(154,165,181)", "stale": "rgb(154,165,181)"}


def _fmt(s: float | None) -> str:
    return "—" if s is None else f"{s:.1f} s"


def waterfall_html(w: Waterfall, bar_px: int = 220, *, render: bool = True) -> str:
    """HTML do painel. Nenhum texto do arquivo entra sem `html.escape`; a barra cheia (caminho crítico) tem contorno branco."""
    if not w.rows:
        return f"<span style='color:rgb(154,165,181)'>{html.escape(w.note)}</span>"
    out = [f"<b>Cascata</b> · total {_fmt(w.total_s)} · caminho crítico {_fmt(w.critical_s)}"
           " <span style='color:rgb(154,165,181)'>(tempo simultâneo não é somado)</span>"]
    for r in w.rows[:MAX_ROWS]:
        pad = int(r.left * bar_px)
        width = max(2, int(r.width * bar_px)) if r.duration_s is not None else 2
        edge = "border:1px solid white;" if r.critical else ""
        label = html.escape(r.name + (f" · {r.camera}" if r.camera else "") + (f" · {r.vray_mode}" if r.vray_mode else ""))
        out.append("&nbsp;" * (2 * r.depth) + f"{label} <span style='color:rgb(154,165,181)'>{_fmt(r.duration_s)}"
                   f"{'' if r.state in ('ok', 'failed') else ' · ' + {'live': 'em curso', 'open': 'em curso ou interrompido', 'stale': 'sem confirmação', 'cancelled': 'cancelado', 'unknown': 'sem resultado'}[r.state]}</span><br>"
                   f"<span style='display:inline-block;margin-left:{pad}px;width:{width}px;height:6px;background:{_COLOR[r.state]};{edge}'></span>")
    if len(w.rows) > MAX_ROWS:
        out.append(f"<span style='color:rgb(154,165,181)'>+{len(w.rows) - MAX_ROWS} linha(s) não mostradas</span>")
    if render:                                                                # rastros do runtime não têm CPU × GPU de render
        modes = " · ".join(f"{m.upper() if m != 'unknown' else 'modo desconhecido'} {_fmt(v)}" for m, v in w.by_mode.items())
        out.append(f"CPU × GPU (render, união): {modes}")
    if w.cameras and render:
        out.append("Por câmera: " + html.escape(" · ".join(f"{c} {d:.1f} s ({m})" for c, d, m in w.cameras[:8])))
    if w.percentile_note and render:
        out.append(f"<span style='color:rgb(154,165,181)'>{html.escape(w.percentile_note)}</span>")
    if w.note:
        out.append(f"<span style='color:rgb(255,194,51)'>{html.escape(w.note)}</span>")
    return "<br>".join(out)


def _summary(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Total (relógio) e caminho crítico = cadeia mais pesada de spans concluídos SEM sobreposição (tempo simultâneo não soma).
    Espelha agent_runtime.span.trace_summary; o bar ainda não pode importá-lo (pin do runtime fixo, ver MC-11)."""
    done = [(s, _ts(s["start"]).timestamp(), _ts(s["end"]).timestamp()) for s in spans if s.get("end")]   # type: ignore[union-attr]
    open_ids = sorted(s["span_id"] for s in spans if not s.get("end"))
    if not done:
        return {"total_s": None, "critical_path": [], "critical_path_s": None, "open_spans": open_ids}
    ordered = sorted(done, key=lambda t: (t[2], t[0]["span_id"]))
    ends = [t[2] for t in ordered]
    best, take, prev = [0.0] * (len(ordered) + 1), [False] * len(ordered), [0] * len(ordered)
    for i, (_s, a, b) in enumerate(ordered):
        j = bisect.bisect_right(ends, a, 0, i)
        prev[i] = j
        if best[j] + (b - a) > best[i]:
            best[i + 1], take[i] = best[j] + (b - a), True
        else:
            best[i + 1] = best[i]
    path, i = [], len(ordered)
    while i > 0:
        if take[i - 1]:
            path.append(ordered[i - 1][0]["span_id"])
            i = prev[i - 1]
        else:
            i -= 1
    return {"total_s": max(t[2] for t in done) - min(t[1] for t in done), "critical_path": path[::-1],
            "critical_path_s": best[-1], "open_spans": open_ids}


def live_vray_mode(runs, now: dt.datetime) -> str | None:
    """"cpu"/"gpu" só se um span V-Ray EM CURSO e fresco declara o modo; senão None (nunca palpite)."""
    modes = set()
    for r in getattr(runs, "runs", runs) or []:
        spans = getattr(r, "spans", None)
        if not spans:
            continue
        for row in build_waterfall(spans, now).rows:
            if row.state == "live" and row.vray_mode in ("cpu", "gpu"):
                modes.add(row.vray_mode)
    return modes.pop() if len(modes) == 1 else None


class LiveRender(NamedTuple):
    title: str                 # "Render 5/8" ou "Render: 2 câmeras concluídas"
    done: int
    total: int | None          # None = o motor não declarou o total
    camera: str | None         # câmera com span vivo agora
    run_id: str | None


def render_progress(runs, now: dt.datetime) -> str | None:
    """Texto do progresso de render na barra, SÓ de span real e vivo. "Render 5/8" exige o total declarado pelo motor
    (unit_total); sem total = "Render 5 câm. concluídas" (indeterminado). Sem render em curso: None."""
    live = live_render(runs, now)
    return None if live is None else live.title


def live_render(runs, now: dt.datetime) -> LiveRender | None:
    """A execução com um span de câmera vivo agora, com o progresso medido pelos spans. Sem span vivo: None."""
    for r in getattr(runs, "runs", runs) or []:
        spans = getattr(r, "spans", None)
        if not spans:
            continue
        rows = [x for x in build_waterfall(spans, now).rows if x.camera]
        current = next((x for x in rows if x.state == "live"), None)
        if current is None:
            continue
        render = [x for x in spans if x.get("stage") == "render" and x.get("camera")]
        done = len({x["camera"] for x in render if x.get("end") and x.get("outcome") == "OK"})   # só render concluído com sucesso
        totals = {x.get("unit_total") for x in render if x.get("unit_total")}
        run_id = getattr(r, "run_id", None)
        if len(totals) == 1 and done <= next(iter(totals)):
            total = next(iter(totals))
            return LiveRender(f"Render {done}/{total}", done, total, current.camera, run_id)
        title = "Render: 1 câmera concluída" if done == 1 else f"Render: {done} câmeras concluídas"   # indeterminado
        return LiveRender(title, done, None, current.camera, run_id)
    return None
