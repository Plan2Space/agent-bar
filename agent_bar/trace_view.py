"""trace_view.py — cascata (waterfall) de uma execução do motor (MISSION-CONTROL-002 MC-R29/R31/R34/R36).

Lê `spans.jsonl` da pasta da execução (somente leitura; o motor escreve) e monta o modelo da cascata: uma linha por span, o
caminho crítico, CPU × GPU do V-Ray e o tempo por câmera. Regras de honestidade:
- tempo simultâneo NÃO é somado (união de intervalos e caminho crítico vêm de `agent_runtime.span.trace_summary`);
- ausente = desconhecido ("—"), nunca 0; `vray_mode` nunca é adivinhado;
- span sem `span_finished` é "em curso" só se a última linha do arquivo for recente, senão "sem confirmação" (não gira);
- percentis só com amostra suficiente (MIN_SAMPLES câmeras), senão diz que a amostra é insuficiente.
Todo texto vindo do arquivo é tratado como texto puro (escapado na saída HTML).
"""
from __future__ import annotations

import datetime as dt
import html
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_runtime.span import trace_summary

SPANS_FILE = "spans.jsonl"
SCHEMA = "p2s_span/1.0"
MAX_BYTES = 2_000_000          # arquivo maior que isso é ignorado (nada de ler gigabytes)
MAX_SPANS = 500
STALE_S = 120.0                # última linha mais velha que isso: span aberto vira "sem confirmação"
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


def read_engine_spans(run_dir: Path) -> list[dict[str, Any]]:
    """Pareia span_started/span_finished por span_id. Linha inválida é ignorada (nunca reparada). Sem arquivo = lista vazia."""
    f = run_dir / SPANS_FILE
    try:
        if not f.is_file() or f.stat().st_size > MAX_BYTES:
            return []
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    spans: dict[str, dict[str, Any]] = {}
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("schema") != SCHEMA or not isinstance(r.get("span_id"), str):
            continue
        start = _ts(r.get("start_ts"))
        if start is None:
            continue
        cur = spans.setdefault(r["span_id"], {})
        cur.update(span_id=r["span_id"], trace_id=str(r.get("trace_id") or ""), parent_span_id=r.get("parent_span_id"),
                   name=str(r.get("name") or r.get("stage") or "?"), stage=r.get("stage"), camera=r.get("camera"),
                   vray_mode=r.get("vray_mode"), start=r["start_ts"], seen=max(cur.get("seen", start), start))
        end = _ts(r.get("end_ts"))
        if r.get("event") == "span_finished" and end is not None and end >= start:
            cur.update(end=r["end_ts"], outcome=_OUTCOME.get(str(r.get("outcome")), "UNKNOWN"), seen=max(cur["seen"], end))
    for s in spans.values():
        s.setdefault("category", "processing")
    return sorted(spans.values(), key=lambda s: (s["start"], s["span_id"]))[:MAX_SPANS]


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


def build_waterfall(spans: list[dict[str, Any]], now: dt.datetime) -> Waterfall:
    w = Waterfall()
    if not spans:
        w.note = "sem spans: a execução não tem spans.jsonl (nada medido)"
        return w
    summ = trace_summary(spans)
    t0 = min(_ts(s["start"]).timestamp() for s in spans)                      # type: ignore[union-attr]
    last_seen = max(s["seen"] for s in spans)
    stale_run = (now - last_seen).total_seconds() > STALE_S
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
            state = {"OK": "ok", "FAILED": "failed", "CANCELLED": "cancelled"}.get(s.get("outcome"), "ok")
            dur: float | None = b - a
        else:
            b, dur, state = a, None, "stale" if stale_run else "live"
        left = (a - t0) / span_s if span_s else 0.0
        width = (b - a) / span_s if span_s and dur is not None else 0.0
        w.rows.append(Row(s["name"], _depth(s, by_id), max(0.0, min(1.0, left)), max(0.0, min(1.0, width)), dur, state,
                          s["span_id"] in crit, s.get("camera"), s.get("vray_mode")))
    renders = [s for s in spans if s.get("stage") == "render" and s.get("end") and s.get("camera")]
    for mode in ("cpu", "gpu", "unknown"):
        iv = [(_ts(s["start"]).timestamp(), _ts(s["end"]).timestamp()) for s in renders if s.get("vray_mode") == mode]  # type: ignore[union-attr]
        w.by_mode[mode] = _union(iv) if iv else None                          # sem render naquele modo = desconhecido, não 0
    w.cameras = [(str(s["camera"]), _ts(s["end"]).timestamp() - _ts(s["start"]).timestamp(),   # type: ignore[union-attr]
                  str(s.get("vray_mode") or "unknown")) for s in renders]
    n = len(w.cameras)
    w.percentile_note = ("" if n >= MIN_SAMPLES else f"percentis: amostra insuficiente ({n} de {MIN_SAMPLES} câmeras)")
    if n >= MIN_SAMPLES:
        d = sorted(c[1] for c in w.cameras)
        w.percentile_note = f"mediana {d[len(d) // 2]:.1f} s · p90 {d[min(n - 1, int(n * 0.9))]:.1f} s (n={n})"
    if summ["open_spans"]:
        w.note = (f"{len(summ['open_spans'])} span(s) sem fim: " + ("sem confirmação (arquivo parado há mais de "
                  f"{int(STALE_S)} s)" if stale_run else "em curso") + "; fora dos totais")
    return w


_COLOR = {"ok": "#3ddc84", "failed": "#ff6b6d", "cancelled": "#ffc233", "live": "#8fb4ff", "stale": "#9aa5b5"}


def _fmt(s: float | None) -> str:
    return "—" if s is None else f"{s:.1f} s"


def waterfall_html(w: Waterfall, bar_px: int = 220) -> str:
    """HTML do painel. Nenhum texto do arquivo entra sem `html.escape`; a barra cheia (caminho crítico) tem contorno branco."""
    if not w.rows:
        return f"<span style='color:#9aa5b5'>{html.escape(w.note)}</span>"
    out = [f"<b>Cascata</b> · total {_fmt(w.total_s)} · caminho crítico {_fmt(w.critical_s)}"
           " <span style='color:#9aa5b5'>(tempo simultâneo não é somado)</span>"]
    for r in w.rows:
        pad = int(r.left * bar_px)
        width = max(2, int(r.width * bar_px)) if r.duration_s is not None else 2
        edge = "border:1px solid #fff;" if r.critical else ""
        label = html.escape(r.name + (f" · {r.camera}" if r.camera else "") + (f" · {r.vray_mode}" if r.vray_mode else ""))
        out.append("&nbsp;" * (2 * r.depth) + f"{label} <span style='color:#9aa5b5'>{_fmt(r.duration_s)}"
                   f"{'' if r.state in ('ok', 'failed') else ' · ' + {'live': 'em curso', 'stale': 'sem confirmação', 'cancelled': 'cancelado'}[r.state]}</span><br>"
                   f"<span style='display:inline-block;margin-left:{pad}px;width:{width}px;height:6px;background:{_COLOR[r.state]};{edge}'></span>")
    modes = " · ".join(f"{m.upper() if m != 'unknown' else 'modo desconhecido'} {_fmt(v)}" for m, v in w.by_mode.items())
    out.append(f"CPU × GPU (render, união): {modes}")
    if w.cameras:
        out.append("Por câmera: " + html.escape(" · ".join(f"{c} {d:.1f} s ({m})" for c, d, m in w.cameras[:8])))
    if w.percentile_note:
        out.append(f"<span style='color:#9aa5b5'>{html.escape(w.percentile_note)}</span>")
    if w.note:
        out.append(f"<span style='color:#ffc233'>{html.escape(w.note)}</span>")
    return "<br>".join(out)
