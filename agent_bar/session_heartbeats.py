"""session_heartbeats.py — lê `session_heartbeat/1.0` do EventStore (somente leitura) e monta `SessionView` (MC-R26).

A sessão escreve (agent-runtime); a barra só lê, em `mode=ro`, no worker de coleta. Campo ausente fica ausente. Heartbeat
velho NÃO vira RUNNING: `effective_state` o rebaixa para STALE. Sem heartbeat da sessão, vale o CHECKPOINT.md, marcado
"checkpoint" (nada de estado inventado). Textos livres são tratados como texto puro pelos componentes.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from agent_bar.activity import Activity
from agent_bar.cockpit.ui.mission import SessionView, progress_model

SCHEMA = "session_heartbeat/1.0"
EVENT_TYPE = "SESSION_HEARTBEAT"
SHOW_WITHIN_S = 24 * 3600.0                        # heartbeat mais velho que isto não é usado (sessão morta); cai no checkpoint
MAX_ROWS = 5000                                    # só os mais recentes: o banco cresce sem retenção (seguimento no runtime)
_STATES = {a.name: a for a in Activity}


def _ts(v: object) -> dt.datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.utcoffset() == dt.timedelta(0) else None


def _str(v: object, cap: int = 1024) -> str | None:
    return v.strip()[:cap] if isinstance(v, str) and v.strip() else None


def _strs(v: object) -> tuple[str, ...]:
    return tuple(x[:1024] for x in v[:64] if isinstance(x, str) and x) if isinstance(v, list) else ()


def read_heartbeats(store_path: Path | None) -> dict[str, dict]:
    """Heartbeat mais novo (pelo instante `ts`) por sessão. Banco ausente/ilegível/registro inválido = ignorado, nunca criado."""
    if store_path is None or not Path(store_path).is_file():
        return {}
    try:
        uri = Path(store_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
            db.execute("PRAGMA query_only=ON")
            rows = db.execute("SELECT payload FROM events WHERE event_type=? ORDER BY id DESC LIMIT ?",
                              (EVENT_TYPE, MAX_ROWS)).fetchall()
    except sqlite3.Error:
        return {}
    best: dict[str, dict] = {}
    for (payload,) in rows:
        try:
            rec = json.loads(payload)
            sid, at = rec["session_id"], _ts(rec["ts"])
        except (ValueError, TypeError, KeyError, RecursionError):
            continue
        if rec.get("schema") != SCHEMA or not isinstance(sid, str) or not sid.strip() or at is None \
                or rec.get("activity_state") not in _STATES:
            continue
        cur = best.get(sid)
        if cur is None or at >= _ts(cur["ts"]):
            best[sid] = rec
    return best


def heartbeat_view(rec: dict, now: dt.datetime) -> SessionView:
    at, started = _ts(rec.get("ts")), _ts(rec.get("started_at"))
    prog = None
    cur, tot, unit = rec.get("progress_current"), rec.get("progress_total"), _str(rec.get("progress_unit"), 64)
    if isinstance(cur, (int, float)) and isinstance(tot, (int, float)) and not isinstance(cur, bool) and unit:
        prog = progress_model(current=float(cur), total=float(tot), unit=unit)
    sid = rec["session_id"].strip()
    return SessionView(
        id=sid, name=_str(rec.get("name"), 64) or sid.split("-")[-1] or sid, state=_STATES[rec["activity_state"]],
        goal=_str(rec.get("goal")), agents=_strs(rec.get("agents")), model=_str(rec.get("model")),
        task=_str(rec.get("current_task")), stage=_str(rec.get("current_stage")),
        started=None if started is None else started.timestamp(), progress=prog,
        waiting_reason=_str(rec.get("blocked_reason")),
        heartbeat_age_s=None if at is None else max(0.0, (now - at).total_seconds()),
        resources=_strs(rec.get("resource_claims")), depends_on=_strs(rec.get("depends_on")),
        links=_strs(rec.get("links")), source="heartbeat")


def merge_views(checkpoint: list[SessionView], heartbeats: dict[str, dict] | None, now: dt.datetime,
                max_age_s: float = SHOW_WITHIN_S) -> list[SessionView]:
    """Heartbeat vence o checkpoint da MESMA sessão (id igual); sessão só com heartbeat aparece; o resto cai no checkpoint.
    Heartbeat mais velho que `max_age_s` é ignorado (o runtime ainda não tem retenção): sessão morta não ocupa a tela."""
    hb = {}
    for sid, rec in (heartbeats or {}).items():
        at = _ts(rec.get("ts"))
        if at is not None and (now - at).total_seconds() <= max_age_s:
            hb[sid.strip()] = rec
    out: list[SessionView] = []
    seen: set[str] = set()
    for v in checkpoint:
        if v.id in hb:
            out.append(heartbeat_view(hb[v.id], now))
            seen.add(v.id)
        else:
            out.append(v)
    out += [heartbeat_view(rec, now) for sid, rec in hb.items() if sid not in seen]
    return out
