"""runtime_traces.py — rastros `span/1.0` do agent-runtime lidos do EventStore (MC-13/MC-14/MC-15, somente leitura).

O runtime escreve (inferência/tentativa `local_job`, `gpu_lease`, `gpu_queue_wait`); a barra só lê, na MESMA conexão `mode=ro` da
observabilidade. Regras de honestidade (as do `trace_view`): span aberto não entra nos totais; tempo simultâneo não é somado
(`trace_summary` do runtime faz a união de intervalos); registro inválido é ignorado, nunca reparado; nada medido = "—", nunca 0.
Se o runtime fixado não tiver `agent_runtime.span`, a lista fica vazia (a barra não quebra).
Limite honesto: lê só os `MAX_ROWS` eventos mais recentes; um span cuja versão FECHADA caiu fora dessa janela aparece como aberto.
Rastros longos (um por dono de GPU, sem fim): a lista mostra os `MAX_SPANS` spans MAIS NOVOS, mas o resumo cobre todos os da janela.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

EVENT_TYPE = "SPAN"
MAX_ROWS = 2000            # só os eventos mais recentes: o EventStore cresce sem retenção
MAX_TRACES = 3             # rastros mais recentes mostrados
MAX_SPANS = 60             # spans por rastro (o resto vira aviso)


@dataclass(frozen=True)
class RuntimeTrace:
    trace_id: str
    spans: list[dict[str, Any]]                 # forma normalizada de `trace_view.build_waterfall`
    summary: dict[str, Any]                     # `agent_runtime.span.trace_summary`
    sessions: tuple[str, ...] = ()
    dropped: int = 0
    last_ts: float = 0.0
    resources: tuple[str, ...] = field(default_factory=tuple)


def _dt(v: object) -> dt.datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None and t.utcoffset() == dt.timedelta(0) else None


def _normal(rec: dict[str, Any]) -> dict[str, Any]:
    """span/1.0 -> forma de `trace_view` (start/end ISO, outcome, seen). O recurso entra no rótulo: 'gpu_lease · gpu'."""
    start, end = _dt(rec["start"]), _dt(rec.get("end"))
    label = rec["name"] + (f" · {rec['resource']}" if rec.get("resource") else "")
    return {"span_id": rec["span_id"], "parent_span_id": rec.get("parent_span_id"), "name": label, "start": rec["start"],
            "end": rec.get("end"), "outcome": rec.get("outcome"), "category": rec.get("category", "processing"),
            "seen": end or start, "camera": None, "vray_mode": None, "stage": None}


def read_runtime_traces(db: sqlite3.Connection) -> list[RuntimeTrace]:
    """Os `MAX_TRACES` rastros com atividade mais recente. `db` já é uma conexão somente-leitura; nada é escrito."""
    try:
        from agent_runtime.span import trace_summary, validate_span
    except ImportError:                                         # runtime fixado sem span/1.0: sem rastros, sem erro
        return []
    try:
        rows = db.execute("SELECT payload FROM events WHERE event_type=? ORDER BY id DESC LIMIT ?", (EVENT_TYPE, MAX_ROWS)).fetchall()
    except sqlite3.Error:
        return []
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:                                            # do mais novo para o mais velho: o fechado vence o aberto
        try:
            rec = json.loads(row[0])
            validate_span(rec)
        except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            continue
        key = (rec["trace_id"], rec["span_id"])
        cur = best.get(key)
        if cur is None or (cur.get("end") is None and rec.get("end") is not None):
            best[key] = rec
    by_trace: dict[str, list[dict[str, Any]]] = {}
    for (trace_id, _sid), rec in best.items():
        by_trace.setdefault(trace_id, []).append(rec)

    def newest(recs: list[dict[str, Any]]) -> float:
        return max((_dt(r.get("end")) or _dt(r["start"])).timestamp() for r in recs)

    out: list[RuntimeTrace] = []
    for trace_id, recs in sorted(by_trace.items(), key=lambda kv: newest(kv[1]), reverse=True)[:MAX_TRACES]:
        recs.sort(key=lambda r: (_dt(r["start"]), r["span_id"]))
        shown = recs[-MAX_SPANS:]                                  # os mais NOVOS; o resumo abaixo cobre todos da janela
        out.append(RuntimeTrace(
            trace_id=trace_id, spans=[_normal(r) for r in shown], summary=trace_summary(recs),
            sessions=tuple(sorted({r["session_id"] for r in shown if r.get("session_id")})), dropped=len(recs) - len(shown),
            last_ts=newest(recs), resources=tuple(sorted({r["resource"] for r in shown if r.get("resource")}))))
    return out
