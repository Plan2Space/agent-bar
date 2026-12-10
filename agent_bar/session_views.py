"""session_views.py — das sessões P2S lidas do CHECKPOINT.md para `SessionView` (MISSION-CONTROL-002 MC-R06/R10).

Mapeamento HONESTO (OBS-R2/R4): o checkpoint é o texto que a própria sessão escreveu, não uma prova de execução.
- "em curso" declarado NÃO vira RUNNING: fica UNKNOWN (anel tracejado, nunca gira) até existir heartbeat/evento (MC-05b).
- "aguardando"/"bloqueada" vira espera declarada, com o trecho literal do checkpoint como motivo.
- "concluída" vira IDLE. Tempo de início não existe no checkpoint: o chip não mostra cronômetro inventado.
A origem fica marcada `checkpoint` e aparece no card.
"""
from __future__ import annotations

import datetime as dt

from agent_bar.activity import SPINNING, WAITING, Activity
from agent_bar.cockpit.ui.mission import SessionView, effective_state
from agent_bar.p2s_sessions import P2SView, SessionRow
from agent_bar.session_heartbeats import merge_views

CHIP_MAX = 3                                   # chips na faixa; o resto vira "+N"
SHOW_WITHIN_S = 24 * 3600.0                    # sessão sem atualização há mais que isto não ocupa a faixa

_STATE = {"em curso": Activity.UNKNOWN, "aguardando": Activity.WAITING_DEPENDENCY,
          "bloqueada": Activity.WAITING_DEPENDENCY, "concluída": Activity.IDLE}


def short_name(name: str) -> str:
    """"P2S-S1-A-FRENTE" -> "FRENTE"; nomes sem hífen ficam como estão."""
    parts = [p for p in name.replace("_", "-").split("-") if p]
    return parts[-1] if len(parts) > 1 else name


def state_rank(view: SessionView) -> int:
    """Quem fica quando falta lugar: executando, falhou, aguardando, o resto."""
    state = effective_state(view)
    return 0 if state in SPINNING else 1 if state is Activity.FAILED else 2 if state in WAITING else 3


def to_view(row: SessionRow, now: dt.datetime) -> SessionView:
    age = max(0.0, (now - row.updated).total_seconds())
    state = _STATE.get(row.state, Activity.UNKNOWN)
    return SessionView(id=row.name, name=short_name(row.name), state=state, goal=row.title or None,
                       waiting_reason=row.waiting if state is Activity.WAITING_DEPENDENCY or row.waiting else None,
                       updated_age_s=age, source="checkpoint",
                       extra={"declared": row.state})


def bar_sessions(view: P2SView | None, now: dt.datetime | None = None,
                 heartbeats: dict | None = None) -> tuple[list[SessionView], int]:
    """(chips visíveis, quantas ficaram de fora). Só sessões não concluídas e atualizadas nas últimas 24 h.
    Heartbeat (se existir) vence o checkpoint da mesma sessão; sessão só com heartbeat também aparece."""
    t = now or dt.datetime.now(dt.timezone.utc)
    rows = [] if view is None or view.error else [r for r in view.sessions
                                                   if r.state != "concluída" and (t - r.updated).total_seconds() <= SHOW_WITHIN_S]
    live = merge_views([to_view(r, t) for r in rows], heartbeats, t)
    live = [v for v in live if v.state is not Activity.IDLE]                  # ociosa/concluída não ocupa a faixa (fica no painel)
    kept = sorted(sorted(range(len(live)), key=lambda i: state_rank(live[i]))[:CHIP_MAX])   # na ordem em que vieram
    return [live[i] for i in kept], max(0, len(live) - CHIP_MAX)
