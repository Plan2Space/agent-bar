"""ollama_activity.py — o que o Ollama está fazendo AGORA, para qualquer chamador (chat, Harness, CLI).

Fonte medida: o tempo de CPU do processo runner numa amostra curta, mais `GET /api/ps` (modelos carregados). Numa
medição com inferência real o runner ficou em 0 % de um núcleo com o modelo carregado e parado, e em 90–104 % durante a
inferência; os contadores de uso de GPU por processo custam uma consulta WMI e não separam a fase de carga.
Limitação: uma inferência quase toda na GPU, com a CPU parada, não é detectada por este sinal.
Sem leitura, ou com um sinal que não decide, o estado é desconhecido, nunca "ocioso".
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import urllib.request
from collections.abc import Callable

from agent_bar.activity import Activity, AgentActivity

SAMPLE_S = 1.0                      # janela da amostra de CPU (roda na thread de coleta, nunca na de UI)
IDLE_MAX_PCT = 5.0                  # % de um núcleo: parado mede 0
BUSY_MIN_PCT = 50.0                 # em inferência mede 90–104; entre os dois limites não dá para dizer
LIMITATION = "limitação: inferência quase toda na GPU, com a CPU parada, não aparece aqui"
PS_URL = "http://127.0.0.1:11434/api/ps"
PS_TIMEOUT_S = 1.0
FILETIME_EPOCH_S = 11_644_473_600     # de 1601 (relógio de criação do Windows) até 1970
_RUNNER = re.compile(r"^(llama-server|ollama_llama_server)(\.exe)?$", re.I)


def runners(procs) -> list:
    """Os processos que executam um modelo do Ollama: `llama-server` filho do Ollama (ou com o caminho dele na linha de
    comando) e, nas versões antigas, `ollama runner`. Um `llama-server` de outra origem não conta."""
    servers = {p.pid for p in procs if p.name.lower() in ("ollama.exe", "ollama")}
    found = []
    for p in procs:
        name, cmd = p.name.lower(), (p.cmdline or "").lower()
        if _RUNNER.match(name):
            if p.ppid in servers or re.search(r"[\\/]\.?ollama[\\/]", cmd):    # uma pasta do Ollama, não um nome parecido
                found.append(p)
        elif name.startswith("ollama") and re.search(r"\brunner\b", cmd):
            found.append(p)
    return found


def process_cpu_sample(pid: int) -> tuple[int, float] | None:
    """(instante de criação, segundos de CPU usuário+kernel) do processo. None = não deu para ler.
    A criação identifica o processo: um PID reaproveitado não é comparado com o anterior."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k32.OpenProcess(0x1000, False, pid)                       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]                # criação, saída, kernel, usuário
        if not k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        ticks = [t.dwHighDateTime << 32 | t.dwLowDateTime for t in times]
        return ticks[0], (ticks[2] + ticks[3]) / 1e7
    finally:
        k32.CloseHandle(handle)


def _sample_of(proc, sample):
    """A amostra, se for do processo que a tabela mostrou: entre a tabela e a amostra o PID pode ter ido para outro."""
    if sample is None or not proc.created:
        return sample
    try:
        listed = dt.datetime.fromisoformat(proc.created.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return sample
    return sample if abs(sample[0] / 1e7 - FILETIME_EPOCH_S - listed) < 1.0 else None


def loaded_models(url: str = PS_URL, timeout: float = PS_TIMEOUT_S) -> list[str] | None:
    """Modelos carregados segundo o servidor. None = o servidor não respondeu (não é "nenhum")."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback nunca passa por proxy
        with opener.open(url, timeout=timeout) as r:
            data = json.loads(r.read(1_000_000))
        return [str(m.get("name", "?"))[:80] for m in data["models"]]
    except Exception:  # noqa: BLE001
        return None


def read_activity(procs, *, cpu_sample: Callable[[int], tuple[int, float] | None] = process_cpu_sample,
                  models: Callable[[], list[str] | None] = loaded_models, sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> AgentActivity:
    """Estado do Ollama com a evidência escrita nas linhas da dica."""
    def result(state: Activity, short: str, *lines: str) -> AgentActivity:
        return AgentActivity(state, lines=list(lines), at=wall(), short=short)

    if procs is None:
        return result(Activity.UNKNOWN, "sem leitura", "sem leitura de atividade: tabela de processos não lida")
    found = runners(procs)
    if not found:                                          # pode rodar fora desta tabela (WSL, contêiner)
        names = models()
        if names == []:
            return result(Activity.IDLE, "ocioso", "nenhum modelo carregado (o servidor não lista nenhum e não há runner)")
        if names:
            return result(Activity.UNKNOWN, "carregado", f"modelo carregado segundo o servidor: {', '.join(names)}",
                          "atividade não medida: nenhum runner na tabela de processos")
        return result(Activity.UNKNOWN, "sem leitura",
                      "sem leitura de atividade: nenhum runner na tabela e o servidor não respondeu")
    start, before = clock(), {p.pid: _sample_of(p, cpu_sample(p.pid)) for p in found}
    sleep(SAMPLE_S)
    elapsed = clock() - start
    used = []
    for pid, first in before.items():
        second = cpu_sample(pid)
        # sem as duas leituras do MESMO processo, ou com o contador recuando, não há número
        if first and second and elapsed > 0 and second[0] == first[0] and second[1] >= first[1]:
            used.append((second[1] - first[1]) / elapsed * 100)
    pct = max(used, default=None)
    cpu = "" if pct is None else f"CPU do runner {pct:.0f}% de um núcleo (amostra de {elapsed:.1f} s)"
    names = models()
    if names == []:
        return result(Activity.UNKNOWN, "indeterminado",
                      "há um runner no ar e o servidor não lista modelo: carga ou descarga em curso (não confirmado)",
                      *([cpu] if cpu else []))
    label = ", ".join(names) if names else "nome não lido"
    if pct is not None and pct >= BUSY_MIN_PCT:
        return result(Activity.RUNNING, "ativo", f"inferência em curso · {cpu}", f"modelo: {label}")
    if len(used) < len(before):                             # um runner sem leitura pode ser o que está trabalhando
        return result(Activity.UNKNOWN, "sem leitura", f"modelo carregado: {label}",
                      "sem leitura de atividade: CPU do runner não lida")
    if pct <= IDLE_MAX_PCT:
        return result(Activity.IDLE, "carregado", f"modelo carregado, CPU parada: {label}", cpu, LIMITATION)
    return result(Activity.UNKNOWN, "indeterminado", f"modelo carregado: {label}",
                  f"{cpu}: muito para dizer parado, pouco para dizer em inferência")
