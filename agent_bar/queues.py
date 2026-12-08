"""queues.py — filas em leitura (MISSION-CONTROL-002 MC-R38, microtarefa MC-15).

Duas filas, ambas SOMENTE LEITURA:

- **EventStore** do agent-runtime: eventos PENDING / RUNNING / DLQ e a outbox PENDING. Vêm da `Observation` que a barra
  já lê (`observability.collect_observation`, `mode=ro`); nenhuma segunda leitura do banco.
- **Árbitro de GPU** do agent-runtime: quem detém a GPU, quem espera (com motivo e há quanto tempo), retenção e
  resfriamento após OOM. Produtor real: `GpuArbiter.peek()` (agent-runtime #103, MC-15). A barra ainda não pode importar o
  runtime novo (pin fixo, ver `pyproject.toml`), então `peek_arbiter` espelha as MESMAS consultas, em `mode=ro` +
  `query_only`: nunca admite, recusa, libera ou expira nada, e não cria arquivo.

Caminho do banco do árbitro: `AGENT_BAR_GPU_ARBITER_DB` (o runtime não publica um padrão). Sem configuração, o árbitro de GPU
aparece como "não configurado", nunca como fila vazia (MC-R39: integração ausente é "não disponível").

Lease vencida (agent-runtime #108): o `peek` é só leitura e não limpa a lease de um dono que parou de renovar, então ela
fica no arquivo até uma chamada do árbitro que escreve. A tela diz "vencida", nunca "ocupada" (seria dado velho como estado
atual) e nunca "livre" (o árbitro não reaproveita a GPU por expiração, GPU-R14).
"""
from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from agent_bar.store_reader import redact_secrets

ARBITER_ENV = "AGENT_BAR_GPU_ARBITER_DB"
NS_PER_S = 1_000_000_000
DASH = "—"


def peek_arbiter(path: Path | str, clock_ns: Callable[[], int] = time.monotonic_ns) -> dict:
    """Espelho de `agent_runtime.gpu.arbiter.GpuArbiter.peek()` (agent-runtime 416a4856, mais o vencimento da lease do
    agent-runtime #108). Idades pelo relógio monotônico do árbitro (o mesmo do sistema); carimbo do futuro vira None.
    `expires_in_s` é o tempo que falta para a lease e fica NEGATIVO depois do prazo (há quanto tempo venceu); `expired` é o
    teste do próprio árbitro (`agora >= expires_ns`). Nada é limpo aqui. Ilegível = `available: False` com o motivo."""
    p = Path(path)
    if not p.is_file():
        return {"available": False, "reason": f"{p.name} não existe"}
    try:
        con = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"{exc.__class__.__name__}: {exc}"}
    try:
        with closing(con):
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            now = clock_ns()

            def age(stamp_ns):
                return None if stamp_ns is None or stamp_ns > now else (now - stamp_ns) / NS_PER_S

            gpu = con.execute("SELECT value FROM gpu_state WHERE key='gpu_uuid'").fetchone()
            lease = con.execute("SELECT * FROM gpu_lease LIMIT 1").fetchone()
            hold = con.execute("SELECT * FROM gpu_hold LIMIT 1").fetchone()
            waiters = [{"owner": r["owner"], "workload": r["workload"], "reason": r["reason"], "queued_s": age(r["since_ns"])}
                       for r in con.execute("SELECT owner,workload,reason,since_ns FROM gpu_waiters ORDER BY since_ns")]
            oom = [{"workload": r["workload"], "count": r["count"], "cool_off_s": max(0.0, (r["until_ns"] - now) / NS_PER_S)}
                   for r in con.execute("SELECT workload,count,until_ns FROM gpu_oom WHERE until_ns>?", (now,))]
            return {"available": True, "gpu_uuid": gpu["value"] if gpu else None,
                    "lease": None if lease is None else {"owner": lease["owner"], "workload": lease["workload"],
                                                         "vram_mib": lease["vram_mib"], "held_s": age(lease["granted_ns"]),
                                                         "expires_in_s": (lease["expires_ns"] - now) / NS_PER_S,
                                                         "expired": now >= lease["expires_ns"]},
                    "hold": None if hold is None else {"owner": hold["owner"], "why": hold["why"], "held_s": age(hold["since_ns"])},
                    "waiters": waiters, "oom_cool_off": oom}
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"{exc.__class__.__name__}: {exc}"}


def read_gpu_queue(env: dict | None = None, peek: Callable[[Path], dict] = peek_arbiter) -> dict | None:
    """None = caminho não configurado (a UI diz "não configurado"); senão o resultado do peek."""
    raw = ((env if env is not None else os.environ).get(ARBITER_ENV) or "").strip()
    return peek(Path(raw)) if raw else None


@dataclass(frozen=True)
class QueueView:
    store: str                     # "lido" | "demonstração" | "indisponível"
    store_reason: str
    pending: int | None = None     # None = não lido (nunca 0 por omissão)
    running: int | None = None
    dlq: int | None = None
    outbox_pending: int | None = None
    gpu: dict | None = None        # peek do árbitro; None = não configurado


def queue_view(observation, gpu: dict | None) -> QueueView:
    obs = observation
    if obs is None or obs.source == "indisponível":
        return QueueView("indisponível", getattr(obs, "reason", "Event Store não lido"), gpu=gpu)
    c = obs.counts or {}
    return QueueView(obs.source, obs.reason, c.get("PENDING", 0), c.get("RUNNING", 0), c.get("DLQ", 0), obs.outbox_pending,
                     gpu)


def _s(v: float | None) -> str:
    if v is None:
        return "?"
    v = int(v)
    return f"{v} s" if v < 120 else f"{v // 60} min"


def _n(v: int | None) -> str:
    return DASH if v is None else str(v)


def _expired_ago(lease: dict) -> str | None:
    """Há quanto tempo a lease venceu, ou None se ela não está vencida. Quem decide é o `expired` do peek (o teste do
    árbitro); um peek sem o campo (runtime anterior ao #108) não afirma vencimento."""
    if not lease.get("expired"):
        return None
    left = lease.get("expires_in_s")
    return _s(None if left is None else max(0.0, -left))


def strip_parts(q: QueueView | None) -> tuple[list[str], list[str]]:
    """Texto curto para a faixa da barra + linhas do tooltip."""
    if q is None:
        return [], []
    # a faixa só ganha texto com leitura real; fonte ausente fica no tooltip e no card (largura da barra, MC-R21)
    parts = [] if q.store == "indisponível" else [f"Fila {_n(q.pending)}"]
    tips = [f"EventStore ({q.store}): pendentes {_n(q.pending)}, em execução {_n(q.running)}, DLQ {_n(q.dlq)}, "
            f"outbox pendente {_n(q.outbox_pending)}"]
    if q.store == "indisponível":
        tips[0] = f"EventStore: {q.store_reason}"
    if q.dlq:
        parts.append(f"DLQ {q.dlq}")
    g = q.gpu
    if g is None:
        tips.append(f"Árbitro de GPU: não configurado ({ARBITER_ENV})")
    elif not g.get("available"):
        parts.append(f"GPU fila {DASH}")
        tips.append(f"Árbitro de GPU: indisponível ({redact_secrets(g.get('reason', ''))[:120]})")
    else:
        w = g.get("waiters") or []
        parts.append(f"GPU fila {len(w)}")
        lease = g.get("lease")
        ago = _expired_ago(lease) if lease else None
        if not lease:
            state = "livre"
        elif ago is not None:
            state = f"lease vencida de {lease['owner']} ({lease['workload']}), venceu há {ago}"
        else:
            state = f"ocupado por {lease['owner']} ({lease['workload']}) há {_s(lease['held_s'])}"
        tips.append(f"Árbitro de GPU: {state}, {len(w)} em espera")
    return parts, tips


def panel_rows(q: QueueView | None) -> list[tuple[str, str, str]]:
    """(rótulo, estado, detalhe) para o card "Filas" do painel."""
    if q is None:
        return [("EventStore", "sem leitura", "")]
    rows: list[tuple[str, str, str]] = []
    if q.store == "indisponível":
        rows.append(("EventStore", "indisponível", q.store_reason))
    else:
        rows.append(("EventStore", f"{_n(q.pending)} pendente(s)", f"em execução {_n(q.running)} · DLQ {_n(q.dlq)} · "
                                                                  f"outbox {_n(q.outbox_pending)} · {q.store}"))
    g = q.gpu
    if g is None:
        rows.append(("Árbitro de GPU", "não configurado", ARBITER_ENV))
        return rows
    if not g.get("available"):
        rows.append(("Árbitro de GPU", "indisponível", redact_secrets(g.get("reason", ""))[:120]))
        return rows
    lease, hold = g.get("lease"), g.get("hold")
    ago = _expired_ago(lease) if lease else None
    if not lease:
        rows.append(("GPU", "livre", ""))
    elif ago is not None:
        rows.append(("GPU", "vencida", f"{lease['owner']} · {lease['workload']} · lease venceu há {ago}"))
    else:
        rows.append(("GPU", "ocupada", f"{lease['owner']} · {lease['workload']} · há {_s(lease['held_s'])}"))
    if hold:
        rows.append(("Retenção", "ativa", f"{hold['owner']} · {hold['why']} · há {_s(hold['held_s'])}"))
    for i, w in enumerate(g.get("waiters") or [], 1):
        rows.append((f"Espera {i}", w["workload"], f"{w['owner']} · {w['reason']} · há {_s(w['queued_s'])}"))
    for o in g.get("oom_cool_off") or []:
        rows.append(("Resfriamento OOM", o["workload"], f"{o['count']} OOM · faltam {_s(o['cool_off_s'])}"))
    return rows
