"""MC-04b: GPU numbers come from the arbiter when it exists, else from a LABELLED read-only nvidia-smi; never invented."""

import pytest

from agent_bar import gpu_telemetry as G

SMI = "NVIDIA GeForce RTX 5080, 35, 2835, 16303, 1\n"


def test_parse_smi_reads_the_first_gpu_from_the_machine():
    v = G.parse_smi(SMI, 5.0)
    assert (v.name, v.temp_c, v.vram_used_mib, v.vram_total_mib, v.util_pct) == ("NVIDIA GeForce RTX 5080", 35.0, 2835.0, 16303.0, 1.0)
    assert v.source == G.SMI_LABEL and not v.authoritative and v.thermal is None and v.admit_new_heavy is None


@pytest.mark.parametrize("out", ["", "garbage", "a,b,c", "x, 1, 2\n"])
def test_unparseable_output_is_unknown(out):
    assert G.parse_smi(out, 1.0) is None


def test_unreadable_fields_are_none_not_zero():
    v = G.parse_smi("GPU, [N/A], N/A, 16303, [Not Supported]\n", 1.0)
    assert v.temp_c is None and v.vram_used_mib is None and v.util_pct is None and v.vram_total_mib == 16303.0


def test_negative_and_non_finite_numbers_are_rejected():
    v = G.parse_smi("GPU, -5, nan, inf, 3\n", 1.0)
    assert v.temp_c is None and v.vram_used_mib is None and v.vram_total_mib is None and v.util_pct == 3.0


STATUS = {"sample": {"name": "RTX 5080", "quality": "VALID", "age_s": 1.0, "temp_c": 61.0, "vram_total_mib": 16303.0,
                     "vram_used_mib": 9000.0, "util_gpu_pct": 76.0},
          "thermal": {"state": "OK", "admit_new_heavy": True}, "lease": {"owner": "P2S-A"},
          "waiters": [{"owner": "P2S-B"}, {"owner": "P2S-C"}]}


def test_arbiter_view_is_authoritative_and_carries_decision_holder_and_queue():
    v = G.arbiter_view(STATUS, 2.0)
    assert v.authoritative and v.thermal == "OK" and v.admit_new_heavy is True and v.holder == "P2S-A" and v.waiters == 2


def test_invalid_or_old_arbiter_samples_are_not_shown():
    assert G.arbiter_view({**STATUS, "sample": {**STATUS["sample"], "quality": "INVALID"}}, 1.0) is None
    assert G.arbiter_view({**STATUS, "sample": {**STATUS["sample"], "age_s": 30.0}}, 1.0) is None


def _meter(arbiter=lambda: None, out=SMI, exe="nvidia-smi", clock=None):
    t = clock or [0.0]
    calls = []
    return G.GpuMeter(clock=lambda: t[0], arbiter=arbiter, exe=lambda: exe,
                      run=lambda e: calls.append(e) or out, min_interval_s=10.0), t, calls


def test_an_injected_arbiter_wins_over_smi_when_present():
    m, _, calls = _meter(arbiter=lambda: STATUS)
    assert m.read().authoritative and calls == []                  # smi never even called


def test_without_arbiter_smi_is_used_labelled_and_throttled():
    m, t, calls = _meter()
    a = m.read()
    assert a.source == G.SMI_LABEL and len(calls) == 1
    t[0] = 5.0
    assert m.read() is a and len(calls) == 1                       # inside the interval: no second query
    t[0] = 11.0
    m.read()
    assert len(calls) == 2


def test_everything_missing_is_unknown():
    assert _meter(exe=None)[0].read() is None
    assert _meter(out=None)[0].read() is None


def test_failed_refresh_does_not_keep_showing_an_old_number():
    m, t, _ = _meter()
    assert m.read() is not None
    t[0] = 11.0
    m._run = lambda e: None                                        # smi now fails
    assert m.read() is None


def test_the_bar_never_calls_the_arbiter_by_default(monkeypatch, tmp_path):
    """GpuArbiter.status() writes to the arbiter DB, so the default source must not consult it (GPU policy untouched)."""
    assert G.no_arbiter() is None and not hasattr(G, "arbiter_status_from_env")
    monkeypatch.setenv("AGENT_BAR_GPU_DB", str(tmp_path / "arbiter.db"))
    (tmp_path / "arbiter.db").write_bytes(b"")
    before = (tmp_path / "arbiter.db").read_bytes()
    m = G.GpuMeter(exe=lambda: None)
    assert m.read() is None
    assert (tmp_path / "arbiter.db").read_bytes() == before and sorted(p.name for p in tmp_path.iterdir()) == ["arbiter.db"]


def test_throttle_covers_the_arbiter_source_too():
    t = [0.0]
    calls = []
    m = G.GpuMeter(clock=lambda: t[0], arbiter=lambda: calls.append(1) or STATUS, exe=lambda: None, min_interval_s=10.0)
    assert m.read().authoritative
    t[0] = 3.0
    m.read()
    t[0] = 9.0
    m.read()
    assert len(calls) == 1
    t[0] = 11.0
    m.read()
    assert len(calls) == 2


@pytest.mark.skipif(G.smi_exe() is None, reason="needs nvidia-smi")
def test_real_nvidia_smi_reading_is_plausible():
    out = G.run_smi(G.smi_exe())
    v = G.parse_smi(out, 1.0)
    assert v is not None and v.vram_total_mib and v.vram_total_mib > 1000 and 0 <= (v.temp_c or 0) < 125
