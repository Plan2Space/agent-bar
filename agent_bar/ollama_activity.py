"""ollama_activity.py — o que o Ollama está fazendo AGORA, para qualquer chamador (chat, Harness, CLI).

Fonte medida: o tempo de CPU do processo runner numa amostra curta, mais `GET /api/ps` (modelos carregados). Numa
medição com inferência real o runner ficou em 0 % de um núcleo com o modelo carregado e parado, e em 90–104 % durante a
inferência; os contadores de uso de GPU por processo custam uma consulta WMI e não separam a fase de carga.
Sem leitura o estado é desconhecido, nunca "ocioso".
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from collections.abc import Callable

from agent_bar.activity import Activity, AgentActivity

SAMPLE_S = 1.0                      # janela da amostra de CPU (roda na thread de coleta, nunca na de UI)
BUSY_PCT = 15.0                     # % de um núcleo: parado mede 0, em inferência mede perto de 100
PS_URL = "http://127.0.0.1:11434/api/ps"
PS_TIMEOUT_S = 1.0
_RUNNER = re.compile(r"^(llama-server|ollama_llama_server)(\.exe)?$", re.I)


def runners(procs) -> list:
    """Os processos que executam um modelo do Ollama: `llama-server` filho do Ollama (ou com o caminho dele na linha de
    comando) e, nas versões antigas, `ollama runner`. Um `llama-server` de outra origem não conta."""
    servers = {p.pid for p in procs if p.name.lower() in ("ollama.exe", "ollama")}
    found = []
    for p in procs:
        name, cmd = p.name.lower(), (p.cmdline or "").lower()
        if _RUNNER.match(name):
            if p.ppid in servers or "ollama" in cmd:
                found.append(p)
        elif name.startswith("ollama") and re.search(r"\brunner\b", cmd):
            found.append(p)
    return found


def process_cpu_seconds(pid: int) -> float | None:
    """CPU (usuário + kernel) já gasta pelo processo. None = não deu para ler."""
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
        return sum((t.dwHighDateTime << 32 | t.dwLowDateTime) for t in times[2:]) / 1e7
    finally:
        k32.CloseHandle(handle)


def loaded_models(url: str = PS_URL, timeout: float = PS_TIMEOUT_S) -> list[str] | None:
    """Modelos carregados segundo o servidor. None = o servidor não respondeu (não é "nenhum")."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback nunca passa por proxy
        with opener.open(url, timeout=timeout) as r:
            data = json.loads(r.read(1_000_000))
        return [str(m.get("name", "?"))[:80] for m in data["models"]]
    except Exception:  # noqa: BLE001
        return None


def read_activity(procs, *, cpu_time: Callable[[int], float | None] = process_cpu_seconds,
                  models: Callable[[], list[str] | None] = loaded_models, sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> AgentActivity:
    """Estado do Ollama com a evidência escrita nas linhas da dica."""
    def result(state: Activity, short: str, *lines: str) -> AgentActivity:
        return AgentActivity(state, lines=list(lines), at=wall(), short=short)

    if procs is None:
        return result(Activity.UNKNOWN, "", "sem leitura de atividade: tabela de processos não lida")
    found = runners(procs)
    if not found:
        return result(Activity.IDLE, "", "nenhum modelo carregado (nenhum runner na tabela de processos)")
    start, before = clock(), {p.pid: cpu_time(p.pid) for p in found}
    sleep(SAMPLE_S)
    elapsed = clock() - start
    used = [(after - before[pid]) / elapsed * 100 for pid in before
            if before[pid] is not None and (after := cpu_time(pid)) is not None and elapsed > 0]
    names = models()
    if names == []:
        return result(Activity.RUNNING, "carregando", "carregando modelo: o runner está no ar e o servidor ainda não o lista")
    label = ", ".join(names) if names else "nome não lido"
    if not used:
        return result(Activity.UNKNOWN, "", f"modelo carregado: {label}",
                      "sem leitura de atividade: CPU do runner não lida")
    pct = max(used)
    if pct >= BUSY_PCT:
        return result(Activity.RUNNING, "", f"inferência em curso · CPU do runner {pct:.0f}% (amostra de {elapsed:.1f} s)",
                      f"modelo: {label}")
    return result(Activity.IDLE, "carregado", f"modelo carregado, sem inferência: {label}",
                  f"CPU do runner {pct:.0f}% (amostra de {elapsed:.1f} s)")
