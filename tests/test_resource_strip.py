"""MC-02b: the resource strip says only what was measured; absent is a dash, stale is stale."""
from agent_bar import gpu_telemetry as G
from agent_bar import host_telemetry as H
from agent_bar.resource_strip import strip_model


def _host(**kw):
    base = dict(taken_s=1.0, cores=16, cpu_pct=28.4, ram_used_mib=9600.0, ram_total_mib=16384.0,
                disks=(H.DiskUse("E:\\", 710.0, 1000.0),))
    base.update(kw)
    return H.HostSample(**base)


def _gpu(taken=1.0, **kw):
    return G.GpuView(G.SMI_LABEL, taken, name="RTX", temp_c=54.2, vram_used_mib=2048.0, vram_total_mib=16384.0,
                     util_pct=12.0, **kw)


def test_nothing_read_hides_the_strip():
    m = strip_model(None, None, 2.0)
    assert not m.visible and m.text == ""


def test_full_reading_text_and_source_tooltip():
    m = strip_model(_host(), _gpu(), 2.0)
    assert m.text == "CPU 28% · RAM 59% · E: 71% · GPU 54 °C"
    assert "não é o árbitro" in m.tooltip and "9,4 / 16,0 GB" in m.tooltip


def test_unknown_values_are_dashes_never_zero():
    m = strip_model(_host(cpu_pct=None, ram_used_mib=None, disks=()), None, 2.0)
    assert m.text == "CPU — · RAM — · GPU —" and "0%" not in m.text


def test_stale_gpu_is_not_shown_as_a_number():
    m = strip_model(_host(), _gpu(taken=1.0), 20.0)
    assert "GPU vencida" in m.text and "54" not in m.text
