"""Espera de teste Qt que observa o trabalho, não o relógio (#321, #340).

O `wait(cond, timeout=15|20)` copiado em vários testes desiste por prazo fixo. Com a máquina carregada (gates de outras
sessões em paralelo), o trabalho em thread ou subprocesso leva mais que o prazo e o teste falha sem bug nenhum.

`settle` espera ENQUANTO o trabalho observado ainda roda (`pending()`):
- a condição vale → True na hora (não deixa o teste verde mais lento);
- o trabalho acabou e, drenada a fila do Qt, a condição não vale → False logo (bug de verdade falha rápido);
- teto (`AGENT_BAR_TEST_WAIT_CEILING_S`, padrão 600 s) só para trabalho pendurado.
O teto é medido em `perf_counter`; o prazo antigo era `monotonic`.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable

CEILING_S = float(os.environ.get("AGENT_BAR_TEST_WAIT_CEILING_S", "600"))
DRAIN_S = 2.0                                                                # fila do Qt depois que o trabalho acaba


def settle(app, cond: Callable[[], bool], pending: Callable[[], bool], *, ceiling: float | None = None,
           drain: float = DRAIN_S) -> bool:
    limit = CEILING_S if ceiling is None else ceiling
    start = time.perf_counter()
    idle_since: float | None = None
    while time.perf_counter() - start < limit:
        app.processEvents()
        if cond():
            return True
        if pending():
            idle_since = None
        else:
            idle_since = idle_since if idle_since is not None else time.perf_counter()
            if time.perf_counter() - idle_since >= drain:
                return False                                                 # acabou e a condição não veio
        time.sleep(0.01)
    return False


class FutureTracker:
    """Embrulha `executor.submit` e diz se algum trabalho enviado ainda roda (o `pending` do settle)."""

    def __init__(self) -> None:
        self.futures: list = []

    def wrap(self, submit: Callable) -> Callable:
        def tracked(*a, **kw):
            fut = submit(*a, **kw)
            self.futures.append(fut)
            return fut
        return tracked

    def pending(self) -> bool:
        return any(not f.done() for f in self.futures)
