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
    assert m.text == "CPU 28% · GPU 12% · VRAM 2,0/16,0 GB · RAM 9,4/16,0 GB · Locks — · E: 71%"
    assert [r.key for r in m.rows] == ["cpu", "gpu", "vram", "ram", "lock", "disk"]   # a ordem da pilha; a GPU é uso, não °C
    assert "54 °C" in m.tooltip
    assert "não é o árbitro" in m.tooltip and "9,4 / 16,0 GB" in m.tooltip


def test_unknown_values_are_dashes_never_zero():
    m = strip_model(_host(cpu_pct=None, ram_used_mib=None, disks=()), None, 2.0)
    assert m.text == "CPU — · GPU — · RAM — · Locks —" and "0%" not in m.text


def test_stale_gpu_is_not_shown_as_a_number():
    m = strip_model(_host(), _gpu(taken=1.0), 20.0)
    assert "GPU vencida" in m.text and "54" not in m.text


def test_zero_total_disk_is_a_dash_in_the_tooltip():
    m = strip_model(_host(disks=(H.DiskUse("X:\\", 0.0, 0.0),)), _gpu(), 2.0)
    line = next(x for x in m.tooltip.split("\n") if x.startswith("Disco X:"))
    assert line == "Disco X:\\: — (—)"


def test_gpu_without_a_name_has_a_clean_label():
    m = strip_model(None, G.GpuView(G.SMI_LABEL, 1.0, name=None, temp_c=50.0), 2.0)
    assert m.tooltip.startswith("GPU: 50 °C")


def test_locks_count_and_vram_dash_when_unknown():
    assert "Locks 2/2" in strip_model(_host(), _gpu(), 2.0, 2, lock_total=2).text
    assert "Locks 0/2" in strip_model(_host(), _gpu(), 2.0, 0, lock_total=2).text
    bare = strip_model(_host(disks=()), _gpu(), 2.0, 2)                          # sem total: só a contagem, no fim
    assert bare.text.endswith("Locks 2")
    warned = strip_model(_host(), _gpu(), 2.0, 0, lock_total=2, lock_warning="sem lock declarado · SketchUp aberto, PID 7")
    row = next(r for r in warned.rows if r.key == "lock")
    assert row.value == "0/2 · sem lock" and row.tone == "attention" and "PID 7" in warned.tooltip
    g = G.GpuView(G.SMI_LABEL, 1.0, name="RTX", temp_c=50.0)
    assert "VRAM —" in strip_model(_host(), g, 2.0).text
