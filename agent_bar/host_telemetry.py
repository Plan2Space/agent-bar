"""host_telemetry.py — uso REAL da máquina (CPU, RAM, discos) para a barra (MISSION-CONTROL-002 MC-R16/R17).

Só biblioteca padrão + ctypes do Windows (nenhuma dependência nova, nada externo). Regras:
- Medida que não deu para ler é `None` (UNKNOWN), nunca 0 e nunca estimativa (OBS-R2).
- A capacidade vem da própria máquina (núcleos, RAM total, tamanho dos discos); nada hardcoded (MC-R17).
- CPU% é diferença entre duas leituras: a primeira leitura devolve `None`.
- A leitura roda no worker de coleta, não na thread gráfica (MC-R23).
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import time
from dataclasses import dataclass, field

MIB = 1024 * 1024


@dataclass(frozen=True)
class DiskUse:
    name: str                       # "E:\\"
    used_mib: float
    total_mib: float


@dataclass(frozen=True)
class HostSample:
    taken_s: float                                  # relógio monotônico da leitura
    cores: int | None = None                        # capacidade detectada
    cpu_pct: float | None = None
    ram_used_mib: float | None = None
    ram_total_mib: float | None = None
    disks: tuple[DiskUse, ...] = field(default_factory=tuple)

    @property
    def ram_pct(self) -> float | None:
        if self.ram_used_mib is None or not self.ram_total_mib:
            return None
        return 100.0 * self.ram_used_mib / self.ram_total_mib

    def age_s(self, now_s: float) -> float:
        return max(0.0, now_s - self.taken_s)


def cpu_percent(prev: tuple[int, int, int] | None, cur: tuple[int, int, int]) -> float | None:
    """`(idle, kernel, user)` em ticks acumulados (kernel inclui idle). None sem leitura anterior ou sem tempo corrido."""
    if prev is None:
        return None
    idle = cur[0] - prev[0]
    total = (cur[1] - prev[1]) + (cur[2] - prev[2])
    if total <= 0 or idle < 0:
        return None
    return max(0.0, min(100.0, 100.0 * (1.0 - idle / total)))


class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    def value(self) -> int:
        return (self.hi << 32) | self.lo


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def system_times() -> tuple[int, int, int] | None:
    if sys.platform != "win32":
        return None
    idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    return idle.value(), kernel.value(), user.value()


def memory_mib() -> tuple[float, float] | None:
    """(usada, total) em MiB, ou None."""
    if sys.platform != "win32":
        return None
    st = _MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)) or not st.ullTotalPhys:
        return None
    return (st.ullTotalPhys - st.ullAvailPhys) / MIB, st.ullTotalPhys / MIB


def fixed_drives() -> list[str]:
    """Discos fixos (não rede, não removível), ex.: ["C:\\", "E:\\"]. `AGENT_BAR_DISKS` ("E:\\;I:\\") restringe."""
    forced = os.environ.get("AGENT_BAR_DISKS")
    if forced:
        return [d for d in forced.split(";") if d]
    if sys.platform != "win32":
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    out = []
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:                # DRIVE_FIXED
                out.append(root)
    return out


def disk_uses(roots: list[str]) -> tuple[DiskUse, ...]:
    out = []
    for r in roots:
        try:
            u = shutil.disk_usage(r)
        except OSError:                                                        # disco sumiu/sem mídia: some da lista
            continue
        out.append(DiskUse(r, u.used / MIB, u.total / MIB))
    return tuple(out)


class HostMeter:
    """Mantém a leitura anterior de CPU. Uma instância por processo; chamada só do worker de coleta."""

    def __init__(self, clock=time.monotonic, times=system_times, memory=memory_mib, drives=fixed_drives,
                 disks=disk_uses, cores=lambda: os.cpu_count()):
        self._clock, self._times, self._memory = clock, times, memory
        self._drives, self._disks, self._cores = drives, disks, cores
        self._prev: tuple[int, int, int] | None = None

    def read(self) -> HostSample:
        cur = self._times()
        cpu = cpu_percent(self._prev, cur) if cur is not None else None
        if cur is not None:
            self._prev = cur
        mem = self._memory()
        return HostSample(taken_s=self._clock(), cores=self._cores(), cpu_pct=cpu,
                          ram_used_mib=None if mem is None else mem[0], ram_total_mib=None if mem is None else mem[1],
                          disks=self._disks(self._drives()))
