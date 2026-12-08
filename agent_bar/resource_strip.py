"""resource_strip.py — faixa de recursos da barra (MISSION-CONTROL-002 MC-R16/R17).

Texto curto e honesto a partir de `Snapshot.host` / `Snapshot.gpu`: medida ausente = "—" (nunca 0), GPU vencida
(GPU-R03) vira "vencida", e a origem da GPU vai no tooltip ("nvidia-smi, leitura apenas, não é o árbitro").
"""
from __future__ import annotations

from dataclasses import dataclass

from agent_bar.gpu_telemetry import STALE_S, GpuView
from agent_bar.host_telemetry import HostSample
from agent_bar.queues import QueueView, strip_parts

DASH = "—"


@dataclass(frozen=True)
class StripModel:
    text: str          # "CPU 28% · RAM 59% · E: 71% · GPU 54 °C"
    tooltip: str
    visible: bool      # False quando nada foi lido (nem host nem GPU)


def _pct(v: float | None) -> str:
    return DASH if v is None else f"{round(v)}%"


def _gib(mib: float | None) -> str:
    return DASH if mib is None else f"{mib / 1024:.1f}".replace(".", ",")


def strip_model(host: HostSample | None, gpu: GpuView | None, now_s: float, locks: int | None = None,
                queues: QueueView | None = None) -> StripModel:
    if host is None and gpu is None and not strip_parts(queues)[0]:              # nada medido: faixa oculta
        return StripModel("", "", False)
    parts: list[str] = []
    tips: list[str] = []
    if host is not None:
        parts += [f"CPU {_pct(host.cpu_pct)}", f"RAM {_pct(host.ram_pct)}"]
        cores = f" ({host.cores} núcleos)" if host.cores else ""
        tips.append(f"CPU: {_pct(host.cpu_pct)}{cores}")
        tips.append(f"RAM: {_gib(host.ram_used_mib)} / {_gib(host.ram_total_mib)} GB")
        for d in host.disks:
            pct = 100.0 * d.used_mib / d.total_mib if d.total_mib else None
            size = f"{_gib(d.used_mib)} / {_gib(d.total_mib)} GB" if d.total_mib else DASH
            tips.append(f"Disco {d.name}: {size} ({_pct(pct)})")
        if host.disks:
            worst = max(host.disks, key=lambda d: d.used_mib / d.total_mib if d.total_mib else 0.0)
            if worst.total_mib:
                parts.append(f"{worst.name.rstrip(chr(92))} {_pct(100.0 * worst.used_mib / worst.total_mib)}")
    if gpu is not None:
        if gpu.age_s(now_s) > STALE_S:
            parts.append("GPU vencida")
            tips.append(f"GPU: leitura vencida ({gpu.age_s(now_s):.0f} s) — {gpu.source}")
        else:
            temp = DASH if gpu.temp_c is None else f"{round(gpu.temp_c)} °C"
            parts.append(f"GPU {temp}")
            if gpu.vram_used_mib is not None and gpu.vram_total_mib:
                parts.append(f"VRAM {_gib(gpu.vram_used_mib)}/{_gib(gpu.vram_total_mib)} GB")
            else:
                parts.append(f"VRAM {DASH}")
            label = f"GPU {gpu.name}:" if gpu.name else "GPU:"
            tips.append(f"{label} {temp}, util {_pct(gpu.util_pct)}, "
                        f"VRAM {_gib(gpu.vram_used_mib)} / {_gib(gpu.vram_total_mib)} GB")
            tips.append(f"Origem: {gpu.source}")
    else:
        parts.append(f"GPU {DASH}")
        tips.append("GPU: sem leitura (nvidia-smi ausente ou falhou)")
    parts.append(f"Locks {DASH if locks is None else locks}")
    tips.append("Locks: arquivos de lock P2S presentes" if locks is not None else "Locks: sem leitura (pasta P2S ausente)")
    qparts, qtips = strip_parts(queues)                                      # filas (MC-15), so leitura
    parts += qparts
    tips += qtips
    return StripModel(" · ".join(parts), "\n".join(tips), True)
