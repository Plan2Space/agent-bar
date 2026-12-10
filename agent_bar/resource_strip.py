"""resource_strip.py — faixa de recursos da barra (MISSION-CONTROL-002 MC-R16/R17).

Texto curto e honesto a partir de `Snapshot.host` / `Snapshot.gpu`: medida ausente = "—" (nunca 0), GPU vencida
(GPU-R03) vira "vencida", e a origem da GPU vai no tooltip ("nvidia-smi, leitura apenas, não é o árbitro").
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from agent_bar.gpu_telemetry import STALE_S, GpuView
from agent_bar.host_telemetry import HostSample
from agent_bar.queues import QueueView, strip_parts

DASH = "—"


@dataclass(frozen=True)
class ResourceRow:
    key: str           # ícone: cpu | gpu | vram | ram | lock | disk | layers
    name: str
    value: str
    tone: str = "normal"                               # normal | ok | attention


@dataclass(frozen=True)
class StripModel:
    text: str          # "CPU 28% · GPU 12% · VRAM 2,0/16,0 GB · RAM 9,4/16,0 GB · Locks 1/2 · E: 71%"
    tooltip: str
    visible: bool      # False quando nada foi lido (nem host nem GPU)
    rows: tuple[ResourceRow, ...] = ()


def expired(m: StripModel) -> StripModel:
    """A mesma faixa quando a coleta parou: nenhum número velho fica na tela como se fosse de agora."""
    rows = tuple(replace(r, value="vencida", tone="attention") for r in m.rows)
    return replace(m, rows=rows, text=" · ".join(f"{r.name} vencida" for r in rows),
                   tooltip="Coleta parada. Última leitura, já vencida:\n" + m.tooltip)


def _pct(v: float | None) -> str:
    return DASH if v is None else f"{round(v)}%"


def _gib(mib: float | None) -> str:
    return DASH if mib is None else f"{mib / 1024:.1f}".replace(".", ",")


def strip_model(host: HostSample | None, gpu: GpuView | None, now_s: float, locks: int | None = None,
                queues: QueueView | None = None, lock_total: int | None = None, lock_warning: str = "",
                lock_unread: bool = False) -> StripModel:
    if host is None and gpu is None and not strip_parts(queues)[0]:              # nada medido: faixa oculta
        return StripModel("", "", False)
    tips: list[str] = []
    cpu: list[ResourceRow] = []
    ram: list[ResourceRow] = []
    disk: list[ResourceRow] = []
    if host is not None:
        cpu = [ResourceRow("cpu", "CPU", _pct(host.cpu_pct))]
        known = host.ram_used_mib is not None and host.ram_total_mib
        ram = [ResourceRow("ram", "RAM", f"{_gib(host.ram_used_mib)}/{_gib(host.ram_total_mib)} GB" if known else DASH)]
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
                disk = [ResourceRow("disk", worst.name.rstrip(chr(92)), _pct(100.0 * worst.used_mib / worst.total_mib))]
    if gpu is not None:
        if gpu.age_s(now_s) > STALE_S:
            video = [ResourceRow("gpu", "GPU", "vencida", "attention")]
            tips.append(f"GPU: leitura vencida ({gpu.age_s(now_s):.0f} s) — {gpu.source}")
        else:
            temp = DASH if gpu.temp_c is None else f"{round(gpu.temp_c)} °C"
            known = gpu.vram_used_mib is not None and gpu.vram_total_mib
            video = [ResourceRow("gpu", "GPU", _pct(gpu.util_pct)),             # uso; a temperatura vai na dica
                     ResourceRow("vram", "VRAM",
                                 f"{_gib(gpu.vram_used_mib)}/{_gib(gpu.vram_total_mib)} GB" if known else DASH)]
            label = f"GPU {gpu.name}:" if gpu.name else "GPU:"
            tips.append(f"{label} {temp}, util {_pct(gpu.util_pct)}, "
                        f"VRAM {_gib(gpu.vram_used_mib)} / {_gib(gpu.vram_total_mib)} GB")
            tips.append(f"Origem: {gpu.source}")
    else:
        video = [ResourceRow("gpu", "GPU", DASH)]
        tips.append("GPU: sem leitura (nvidia-smi ausente ou falhou)")
    held = DASH if locks is None else (f"{locks}/{lock_total}" if lock_total else str(locks))
    tone = "ok" if locks else "normal"
    if lock_warning:
        held, tone = f"{held} · sem lock", "attention"
    elif lock_unread:                                  # sem a tabela de processos o que não tem arquivo não é "livre"
        held, tone = (f"{locks} · resto ?" if locks else "sem leitura"), "normal"
    lock = ResourceRow("lock", "Locks", held, tone)
    tips.append("Locks: arquivos de lock P2S presentes" if locks is not None else "Locks: sem leitura (pasta P2S ausente)")
    if lock_warning:
        tips.append(f"Atenção: {lock_warning}")
    if lock_unread:
        tips.append("Processos não lidos: não dá para afirmar que o resto está livre")
    qparts, qtips = strip_parts(queues)                                      # filas (MC-15), so leitura
    tips += qtips
    rows = [*cpu, *video, *ram, lock, *disk]
    rows += [ResourceRow("layers", *part.rsplit(" ", 1)) for part in qparts]
    return StripModel(" · ".join(f"{r.name} {r.value}" for r in rows), "\n".join(tips), True, tuple(rows))
