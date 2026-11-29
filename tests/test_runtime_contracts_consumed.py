"""O agent-runtime fixado traz os contratos que o Chat vai consumir (ADR 0014): estrategia sem LLM, autorizacao por pedido, design_request.

Nao ha geracao pelo Chat ainda; este teste so prova que o pin contem o que a ADR 0014 diz que existe no runtime.
"""
from __future__ import annotations

import pytest

routing = pytest.importorskip("agent_runtime.routing")
design_request = pytest.importorskip("agent_runtime.design_request")


def test_the_pinned_runtime_knows_deterministic_only_and_the_per_request_authorization():
    assert "DETERMINISTIC_ONLY" in routing.STRATEGIES
    assert set(routing.PER_REQUEST_FIELDS) == {"cloud_authorized", "cloud_token_budget", "auto_escalation"}
    p = routing.resolve_request_policy(routing.Policy(cloud_authorized=True, cloud_token_budget=10, auto_escalation=True))
    assert (p.cloud_authorized, p.cloud_token_budget, p.auto_escalation) == (False, 0, False)


def test_the_pinned_runtime_validates_a_design_request_and_never_raises():
    assert design_request.validate(None)[0]["code"] == "BAD_TYPE"
    assert design_request.validate({"schema": "design_request/1.0"})  # missing fields: typed errors
