"""MC-04a: host telemetry is real, comes from the machine, and is None (never 0) when it cannot be read."""

import sys

import pytest

from agent_bar import host_telemetry as H


def test_cpu_percent_is_a_difference_and_first_reading_is_unknown():
    assert H.cpu_percent(None, (100, 200, 100)) is None
    # 100 ticks elapsed (kernel+user), 25 of them idle → 75 % busy
    assert H.cpu_percent((0, 0, 0), (25, 60, 40)) == pytest.approx(75.0)
    assert H.cpu_percent((10, 20, 10), (10, 20, 10)) is None            # no time elapsed
    assert H.cpu_percent((50, 100, 100), (40, 150, 150)) is None        # counters went backwards: not a measure


def test_cpu_percent_is_clamped():
    assert H.cpu_percent((0, 0, 0), (0, 100, 0)) == 100.0
    assert H.cpu_percent((0, 0, 0), (100, 100, 0)) == 0.0


def _meter(times, memory=(1024.0, 4096.0)):
    it = iter(times)
    return H.HostMeter(clock=lambda: 5.0, times=lambda: next(it), memory=lambda: memory,
                       drives=lambda: ["X:\\"], disks=lambda roots: (H.DiskUse("X:\\", 10.0, 40.0),),
                       cores=lambda: 16)


def test_meter_needs_two_readings_for_cpu_and_reports_capacity_from_the_machine():
    m = _meter([(0, 0, 0), (25, 60, 40)])
    first = m.read()
    assert first.cpu_pct is None and first.cores == 16 and first.ram_total_mib == 4096.0
    second = m.read()
    assert second.cpu_pct == pytest.approx(75.0) and second.ram_pct == pytest.approx(25.0)
    assert second.disks[0].total_mib == 40.0 and second.age_s(7.5) == 2.5


def test_unreadable_sources_are_unknown_not_zero():
    m = H.HostMeter(clock=lambda: 1.0, times=lambda: None, memory=lambda: None, drives=lambda: [],
                    disks=lambda r: (), cores=lambda: None)
    s = m.read()
    assert s.cpu_pct is None and s.ram_used_mib is None and s.ram_pct is None and s.cores is None and s.disks == ()


def test_disk_that_disappears_is_dropped_not_fatal(tmp_path):
    ok = H.disk_uses([str(tmp_path), str(tmp_path / "no-such-drive")])
    assert [d.name for d in ok] == [str(tmp_path)] and ok[0].total_mib > 0


def test_drives_can_be_restricted_by_env(monkeypatch):
    monkeypatch.setenv("AGENT_BAR_DISKS", "E:\\;I:\\")
    assert H.fixed_drives() == ["E:\\", "I:\\"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows host API")
def test_real_windows_readings_are_plausible():
    a = H.system_times()
    assert a is not None and all(v >= 0 for v in a)
    used, total = H.memory_mib()
    assert 0 < used <= total and total >= 512
    assert H.fixed_drives()                                              # at least the system drive
    m = H.HostMeter()
    m.read()
    s = m.read()
    assert s.cores and s.cores >= 1 and (s.cpu_pct is None or 0.0 <= s.cpu_pct <= 100.0)
    assert s.ram_total_mib and s.disks


def test_collect_snapshot_carries_the_host_sample():
    from agent_bar import collectors
    assert isinstance(collectors._HOST, H.HostMeter)
