"""A7 do auditor: a suíte não usa o temp do sistema. O guard de sessão do conftest reprova TEMP/TMP/TMPDIR (ou o temp do
Python) dentro de %LOCALAPPDATA%\\Temp ou %SYSTEMROOT%\\Temp, e os ambientes mínimos dos agentes falsos levam TEMP/TMP."""
from __future__ import annotations

import os
import tempfile

from tests.conftest import temp_violations
from tests.platform.adapter_contract import ContractContext, child_temp_env


def test_temp_inside_the_system_temp_is_a_violation(tmp_path):
    local = tmp_path / "Local"
    env = {"LOCALAPPDATA": str(local), "SYSTEMROOT": str(tmp_path / "Win"),
           "TEMP": str(local / "Temp"), "TMP": str(local / "Temp" / "sub"), "TMPDIR": str(tmp_path / "ok")}
    bad = temp_violations(env)
    assert any(b.startswith("TEMP=") for b in bad) and any(b.startswith("TMP=") for b in bad)
    assert not any(b.startswith("TMPDIR=") for b in bad)


def test_a_temp_outside_the_system_temp_is_fine(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local"), "SYSTEMROOT": str(tmp_path / "Win"),
           "TEMP": str(tmp_path / "Localx" / "Temp"), "TMP": str(tmp_path / "e")}
    assert [b for b in temp_violations(env) if not b.startswith("tempfile.")] == []


def test_this_suite_does_not_run_on_the_system_temp():
    if os.environ.get("CI"):
        return                                                               # no runner o temp do sistema é o esperado
    assert temp_violations() == []


def test_fake_agent_envs_carry_temp_so_a_child_python_does_not_fall_back_to_the_system_temp():
    expected = {"TEMP": tempfile.gettempdir(), "TMP": tempfile.gettempdir()}
    assert child_temp_env() == expected
    base = ContractContext().base_env
    assert (base["TEMP"], base["TMP"]) == (expected["TEMP"], expected["TMP"])
