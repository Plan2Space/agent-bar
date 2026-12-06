"""gpu_telemetry.py — GPU/VRAM/temperatura para a barra (MISSION-CONTROL-002 MC-R16/R18, GPU-RESOURCE-SAFETY-001 GPU-R12).

Duas fontes, em ordem, e a tela diz QUAL usou:

1. **Árbitro** (`GpuArbiter.status()` do agent-runtime), quando existe um árbitro com monitor batendo. É a fonte
   autoritativa: a UI só mostra o que ele decide. Ativada por `AGENT_BAR_GPU_DB` (caminho do SQLite do árbitro).
2. **nvidia-smi, só leitura** (rótulo "nvidia-smi, leitura apenas, não é o árbitro"), usada SÓ para MOSTRAR números
   enquanto não há árbitro em produção (agent-runtime M3). Nunca admite nem nega nada, é limitada a uma consulta por
   `MIN_INTERVAL_S` e roda no worker de coleta, nunca na thread gráfica.

Falha ou ausência = `None` (UNKNOWN). Nunca um número inventado, nunca 0 no lugar de "não li".
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

MIN_INTERVAL_S = 10.0                  # no máximo uma consulta ao nvidia-smi por este tempo
STALE_S = 6.0                          # GPU-R03: amostra mais velha que isto é vencida
SMI_LABEL = "nvidia-smi, leitura apenas, não é o árbitro"
ARBITER_LABEL = "árbitro de GPU"
_QUERY = "name,temperature.gpu,memory.used,memory.total,utilization.gpu"


@dataclass(frozen=True)
class GpuView:
    source: str                              # ARBITER_LABEL | SMI_LABEL
    taken_s: float                           # relógio monotônico da leitura
    name: str | None = None
    temp_c: float | None = None
    vram_used_mib: float | None = None
    vram_total_mib: float | None = None
    util_pct: float | None = None
    thermal: str | None = None               # só o árbitro decide (ex.: "OK", "HOLD"); nvidia-smi nunca preenche
    admit_new_heavy: bool | None = None      # idem
    holder: str | None = None                # dono do lease (árbitro)
    waiters: int | None = None               # fila de espera (árbitro)

    def age_s(self, now_s: float) -> float:
        return max(0.0, now_s - self.taken_s)

    @property
    def authoritative(self) -> bool:
        return self.source == ARBITER_LABEL


def _num(text: str) -> float | None:
    t = text.strip()
    if not t or t.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") and v >= 0 else None


def parse_smi(output: str, taken_s: float) -> GpuView | None:
    """Primeira GPU da saída `--format=csv,noheader,nounits`. Campo ilegível vira None; linha inteira ruim = None."""
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            continue
        name, temp, used, total, util = parts
        return GpuView(SMI_LABEL, taken_s, name=name or None, temp_c=_num(temp), vram_used_mib=_num(used),
                       vram_total_mib=_num(total), util_pct=_num(util))
    return None


def smi_exe() -> str | None:
    return shutil.which("nvidia-smi")


def run_smi(exe: str, timeout_s: float = 3.0) -> str | None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        r = subprocess.run([exe, f"--query-gpu={_QUERY}", "--format=csv,noheader,nounits"], capture_output=True,
                           text=True, timeout=timeout_s, creationflags=flags, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def arbiter_view(status: dict, taken_s: float) -> GpuView | None:
    """Converte `GpuArbiter.status()` (GPU-R12). Amostra inválida/vencida não vira número."""
    s = status.get("sample") or {}
    if s.get("quality") == "INVALID" or (s.get("age_s") is not None and s["age_s"] > STALE_S):
        return None
    th = status.get("thermal") or {}
    lease = status.get("lease")
    return GpuView(ARBITER_LABEL, taken_s, name=s.get("name"), temp_c=s.get("temp_c"),
                   vram_used_mib=s.get("vram_used_mib"), vram_total_mib=s.get("vram_total_mib"),
                   util_pct=s.get("util_gpu_pct"), thermal=th.get("state"), admit_new_heavy=th.get("admit_new_heavy"),
                   holder=None if not lease else lease.get("owner"), waiters=len(status.get("waiters") or []))


def arbiter_status_from_env() -> dict | None:
    """`GpuArbiter.status()` se `AGENT_BAR_GPU_DB` aponta para um árbitro E o pacote do agent-runtime tem `gpu`.

    Sem monitor batendo, o próprio árbitro recusa/avisa e o `sample` vem inválido: vira None acima."""
    db = os.environ.get("AGENT_BAR_GPU_DB")
    if not db or not os.path.isfile(db):
        return None
    try:
        from agent_runtime.gpu.arbiter import GpuArbiter
        from agent_runtime.gpu.nvml import NvmlSource
        return GpuArbiter(db, NvmlSource(), monitor_required=False).status()
    except Exception:                                                       # noqa: BLE001  pacote antigo, NVML ausente, DB corrompido
        return None


class GpuMeter:
    """Uma instância por processo, usada só no worker de coleta."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, arbiter=arbiter_status_from_env,
                 exe=smi_exe, run=run_smi, min_interval_s: float = MIN_INTERVAL_S):
        self._clock, self._arbiter, self._exe, self._run = clock, arbiter, exe, run
        self._min = min_interval_s
        self._last: GpuView | None = None
        self._last_try: float | None = None

    def read(self) -> GpuView | None:
        now = self._clock()
        status = self._arbiter()
        if status is not None:
            view = arbiter_view(status, now)
            if view is not None:
                self._last, self._last_try = view, now
                return view
        if self._last_try is not None and now - self._last_try < self._min:
            return self._last if self._last is not None and self._last.age_s(now) <= self._min * 2 else None
        self._last_try = now
        exe = self._exe()
        out = self._run(exe) if exe else None
        self._last = parse_smi(out, now) if out else None
        return self._last
