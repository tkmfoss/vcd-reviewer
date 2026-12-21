"""Window boundaries and streaming diagnostics for issue #19."""

import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from vcdreviewer.parser import read_vcd
from vcdreviewer.report import build_report
from vcdreviewer.timing import TimingOptions

SCRIPT = Path(__file__).resolve().parents[1] / "vcd-reviewer.py"
HEADER = """$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var wire 1 d data $end
$var wire 4 b bus [3:0] $end
$upscope $end
$enddefinitions $end
"""


def trace(tmp_path, body):
    path = tmp_path / "trace.vcd"
    path.write_text(HEADER + body + "\n")
    return path


def analyze(path, glitch=0, **options):
    timing = TimingOptions(**options)
    signals, scale, end = read_vcd(path, glitch_limit=glitch, timing=timing)
    report = build_report(path, signals, scale, end, glitch_limit=glitch, timing=timing)
    return report["signals"]


def run(path, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "-l", str(path), *args],
                          text=True, capture_output=True)


def test_edges_at_both_bounds_and_no_clipped_pulses(tmp_path):
    path = trace(tmp_path, """
#0 0! 0d b0000 b
#2 1! 1d
#3 0! 0d
#9 1d
#10 1! 0d
#15 0! b0010 b
#19 1d
#20 1!
#21 0d 0! b1111 b
#22 1!
""")
    clock, data, bus = analyze(path, start=10, end=20, glitch=3)
    assert clock["clock"]["rising_edges"] == 2
    assert clock["clock"]["frequency_hz"] == pytest.approx(100e6)
    assert [row["toggles"] for row in (clock, data, bus)] == [3, 2, 1]
    assert data["glitches"] == 0
    assert clock["glitches"] == 0


def test_quiet_and_replaced_carried_levels(tmp_path):
    path = trace(tmp_path, "#0 0! xd b0 b\n#5 bxxxx b\n#15 1d")
    clock, data, bus = analyze(path, start=5, end=10)
    assert not clock["stuck_xz"]
    assert data["stuck_xz"] and data["toggles"] == 0
    assert bus["stuck_xz"] and bus["toggles"] == 1


def test_setup_inclusive_order_independent_and_unique(tmp_path):
    path = trace(tmp_path, """
#0 0! 0d b0 b
#7 1d
#8 0d
#9 0d
#10 1d 1! b1 b
#11 0!
#12 1!
#13 0d
""")
    clock, data, bus = analyze(path, setup=2)
    assert not clock["timing"]
    assert data["timing"]["setup"] == {"count": 2, "first": 8}
    assert bus["timing"]["setup"] == {"count": 1, "first": 10}
    _, data, bus = analyze(path, setup=0)
    assert data["timing"]["setup"] == bus["timing"]["setup"] == {"count": 1, "first": 10}
    _, data, _ = analyze(path, start=9, end=11, setup=3)
    assert data["timing"]["setup"] == {"count": 1, "first": 10}


def test_setup_uses_selected_clock_and_excludes_outside_edges(tmp_path):
    path = trace(tmp_path, "#0 0! 0d\n#5 1!\n#6 1d")
    clk, data, _ = analyze(path, clock="tb.data", setup=1)
    assert clk["timing"]["setup"]["first"] == 5
    assert data["is_clock"]
    assert not analyze(path, clock="data", end=5, setup=1)[0]["timing"]


@pytest.mark.parametrize("body, expected", [
    ("#5 b1 b #7 b11 b", 1),            # exact threshold
    ("#5 b1 b #8 b11 b", 0),
    ("#5 b1 b #6 b0 b", 0),             # one bit bouncing
    ("#5 b11 b #6 b0 b", 0),            # simultaneous bits reversing together
    ("#5 b1 b #5 b11 b", 0),            # atomic, same tick
    ("#5 b1 b #6 b11 b #6 b1 b", 0),   # no net change at tick 6
    ("#5 b1 b #6 bxx b #7 b11 b", 0),
    ("#5 b1 b #6 b11 b #7 b111 b", 2),
])
def test_bus_skew_pairs(tmp_path, body, expected):
    path = trace(tmp_path, "#0 b0 b " + body)
    event = analyze(path, bus_skew=2)[2]["timing"].get("bus_skew", {})
    assert event.get("count", 0) == expected
    if expected:
        assert event["first"] == 5


def test_transient_scalar_and_partial_vector_unknowns(tmp_path):
    path = trace(tmp_path, """
#0 x! 1d b0 b
#5 Xd b00Z1 b
#6 Zd b00x1 b
#8 0d b0011 b
#20 xd bxx b
#24 1d b0 b
""")
    clock, data, bus = analyze(path, glitch=3)
    assert clock["stuck_xz"] and not clock["timing"]
    for row in (data, bus):
        assert not row["stuck_xz"]
        assert row["timing"]["transient_xz"] == {"count": 1, "first": 5}
    for options in ({"start": 6}, {"end": 7}):
        for row in analyze(path, glitch=3, **options):
            assert "transient_xz" not in row["timing"]


def test_cli_all_formats_and_file_output(tmp_path):
    path = trace(tmp_path, "#0 0! 0d b0 b #4 1d b1 b #5 1! b11 b #6 xd #8 0d #10 0!")
    args = ("--from", "2", "--to", "8", "--setup", "1", "--bus-skew", "1", "-g", "2")
    result = run(path, *args)
    assert result.returncode == 0
    assert "Window: [2, 8]" in result.stdout
    assert "setup violation(s) (first at 4)" in result.stdout
    assert "bus skew event(s) (first at 4)" in result.stdout
    assert "transient X/Z excursion(s) (first at 6)" in result.stdout
    out = tmp_path / "report.json"
    result = run(path, *args, "-f", "json", "-o", str(out))
    assert result.returncode == 0 and not result.stdout
    report = json.loads(out.read_text())
    assert report["metadata"]["duration"] == 6
    assert report["signals"][2]["timing"]["setup"]["count"] == 2
    rows = list(csv.DictReader(io.StringIO(run(path, *args, "-f", "csv").stdout)))
    assert rows[1]["window_start"] == "2" and rows[1]["window_end"] == "8"
    assert rows[1]["transient_xz_first"] == "6"
    assert rows[2]["bus_skew_count"] == "1"
    assert rows[2]["setup_count"] == "2"


@pytest.mark.parametrize("args", [
    ("--from", "-1"), ("--to", "0"), ("--from", "6", "--to", "5"),
    ("--from", "5", "--to", "5"), ("--setup", "-1"), ("-g", "-2"),
    ("--bus-skew", "-1"), ("--setup", "1", "-c", "missing"),
    ("--from", "11"), ("--setup", "1.5"),
])
def test_invalid_options_exit_cleanly(tmp_path, args):
    result = run(trace(tmp_path, "#0 0! #10 1!"), *args)
    assert result.returncode == 2
    assert "error:" in result.stderr and "Traceback" not in result.stderr
    assert not result.stdout


def test_glitch_flag_alone_detects_transient_without_stuck_warning(tmp_path):
    path = trace(tmp_path, "#0 0d b1 b #10 xd b0z b #12 1d b1 b")
    report = json.loads(run(path, "-g", "2", "-f", "json").stdout)
    for row in report["signals"][1:]:
        assert row["timing"]["transient_xz"] == {"count": 1, "first": 10}
        assert row["glitches"] == 0
        assert not row["stuck_xz"]


def test_short_pulse_starting_at_left_edge_is_complete(tmp_path):
    path = trace(tmp_path, "#0 0d #10 1d #11 1d #12 0d #15 1d")
    data = analyze(path, start=10, end=12, glitch=3)[1]
    assert data["glitches"] == 1 and data["toggles"] == 2


def test_partial_input_still_suppresses_exports(tmp_path):
    path = trace(tmp_path, "#0 0! #1 1! #bad #2 0!")
    result = run(path, "--to", "1", "--tolerant", "--setup", "0", "-f", "json")
    assert result.returncode == 2 and not result.stdout
    assert "export suppressed" in result.stderr


def test_real_signal_cannot_serve_as_clock(tmp_path):
    path = trace(tmp_path, "#0 r0 d #1 r1 d")
    path.write_text(path.read_text().replace("wire 1 d", "real 1 d"))
    result = run(path, "--clock", "data", "--setup", "0")
    assert result.returncode == 2 and "one-bit clock" in result.stderr
