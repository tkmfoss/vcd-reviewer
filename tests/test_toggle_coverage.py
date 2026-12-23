"""Bit direction tracking, report formats and the optional CI threshold."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from vcdreviewer.coverage import ToggleCoverage
from vcdreviewer.parser import read_vcd
from vcdreviewer.report import build_report
from vcdreviewer.timing import TimingOptions


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "coverage.vcd"


def trace(tmp_path, declarations, changes):
    path = tmp_path / "input.vcd"
    path.write_text(f"{declarations}\n$enddefinitions $end\n{changes}\n")
    return path


def run(path, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "vcd-reviewer.py"), "-l", str(path), *args],
        capture_output=True, text=True,
    )


def test_mixed_directions_and_disjoint_ranges():
    coverage = ToggleCoverage(8, "[7:0]")
    coverage.observe(None, "00110000")
    coverage.observe("00110000", "00110000")
    coverage.observe("00110000", "11000011")
    coverage.observe("11000011", "11000001")
    assert coverage.summary() == {
        "covered_bits": 1, "total_bits": 8, "percent": 12.5,
        "missing_fall": ["[7:6]", "[0]"],
        "missing_rise": ["[5:4]"],
        "missing_both": ["[3:2]"],
    }


@pytest.mark.parametrize("reference, expected", [
    ("[0:3]", "[0:2]"), ("[7:4]", "[7:5]"), ("[-2:1]", "[-2:0]"),
    ("data[3:0]", "[3:1]"), ("data", "[3:1]"),
])
def test_reference_order(reference, expected):
    coverage = ToggleCoverage(4, reference)
    coverage.observe("0000", "0001")
    coverage.observe("0001", "0000")
    assert coverage.summary()["missing_both"] == [expected]


def test_unknowns_break_only_the_affected_bits(tmp_path):
    path = trace(tmp_path, "$var wire 4 ! data [0:3] $end",
                 "#0 b0000 ! #1 bXZ11 ! #2 b1100 ! #3 b00xz !")
    signals, _, _ = read_vcd(path, toggle_coverage=True)
    coverage = signals["!"]["stats"]["coverage"].summary()
    assert coverage["covered_bits"] == 2
    assert coverage["missing_rise"] == ["[0:1]"]
    assert coverage["missing_fall"] == coverage["missing_both"] == []


def test_short_values_same_tick_aliases_and_unequal_widths(tmp_path):
    path = trace(tmp_path, """$var wire 3 ! data $end
$var wire 3 ! alias $end
$var wire 1 d enabled $end
$var wire 4 q idle $end
$var real 1 r temperature $end""",
                 "#0 b0 ! 0d r1.0 r #1 b1 ! 1d b0 ! 0d r2.0 r")
    result = run(path, "--toggle-coverage", "-f", "json")
    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["toggle_coverage"] == {
        "covered_bits": 2, "total_bits": 8, "percent": 25,
    }
    bus, scalar, idle, real = report["signals"]
    assert bus["toggle_coverage"]["missing_both"] == ["[2:1]"]
    assert scalar["toggle_coverage"]["percent"] == 100
    assert idle["toggle_coverage"]["missing_both"] == ["[3:0]"]
    assert "toggle_coverage" not in real


def test_window_counts_only_inclusive_transitions(tmp_path):
    path = trace(tmp_path, "$var wire 2 ! d $end",
                 "#0 b00 ! #1 b10 ! #2 b00 ! #3 b01 ! #4 b00 ! #5 b11 !")
    timing = TimingOptions(start=3, end=4)
    signals, scale, end = read_vcd(path, timing=timing, toggle_coverage=True)
    report = build_report(path, signals, scale, end, timing=timing)
    assert report["toggle_coverage"]["percent"] == 50
    assert report["signals"][0]["toggle_coverage"]["missing_both"] == ["[1]"]
    assert report["signals"][0]["toggles"] == 2


def test_example_text_and_unchanged_counts():
    result = run(EXAMPLE, "--toggle-coverage")
    assert result.returncode == 0
    assert "1/4 bits covered (25%) · missing both directions on [3:1]" in result.stdout
    assert "4/4 bits covered (100%)" in result.stdout
    assert "5/8 bits covered (62.5%)" in result.stdout
    assert "6 value changes, 0 warning(s)" in result.stdout


def test_csv_includes_timing_and_coverage():
    result = run(EXAMPLE, "--toggle-coverage", "-f", "csv", "--bus-skew", "1")
    partial, full = csv.DictReader(io.StringIO(result.stdout))
    assert partial["missing_both"] == "[3:1]"
    assert partial["coverage_percent"] == "25.0"
    assert full["covered_bits"] == "4"
    assert full["overall_coverage_percent"] == "62.5"
    assert full["bus_skew_count"] == "0"


@pytest.mark.parametrize("target, code", [
    ("0", 0), ("62.5", 0), ("62.5001", 1), ("75", 1), ("100", 1),
])
def test_threshold_still_writes_json_report(tmp_path, target, code):
    out = tmp_path / "report.json"
    result = run(EXAMPLE, "--toggle-coverage", "--min-toggle-coverage", target,
                 "-f", "json", "-o", str(out))
    assert result.returncode == code and not result.stdout
    assert json.loads(out.read_text())["toggle_coverage"] == {
        "covered_bits": 5, "total_bits": 8, "percent": 62.5,
    }
    assert bool(result.stderr) == bool(code)


@pytest.mark.parametrize("target", ["-1", "100.1", "nan", "Infinity", "abc"])
def test_invalid_target(target):
    result = run(EXAMPLE, "--toggle-coverage", "--min-toggle-coverage", target)
    assert result.returncode == 2
    assert "Traceback" not in result.stderr and not result.stdout


def test_target_requires_coverage_flag():
    result = run(EXAMPLE, "--min-toggle-coverage", "0")
    assert result.returncode == 2
    assert "requires --toggle-coverage" in result.stderr


def test_no_eligible_bits_is_not_a_pass(tmp_path):
    path = trace(tmp_path, "$var real 1 r temp $end", "#0 r0 r")
    assert "N/A" in run(path, "--toggle-coverage").stdout
    result = run(path, "--toggle-coverage", "--min-toggle-coverage", "0", "-f", "json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["toggle_coverage"]["percent"] is None
    assert "N/A" in result.stderr


def test_partial_report_cannot_pass_threshold(tmp_path):
    path = trace(tmp_path, "$var wire 1 ! data $end", "#0 0! #1 1! #bad #2 0!")
    result = run(path, "--tolerant", "--toggle-coverage", "--min-toggle-coverage", "0")
    assert result.returncode == 2
    assert "PARTIAL REPORT" in result.stdout


def test_long_stream_and_opt_in_storage(tmp_path):
    path = trace(tmp_path, "$var wire 4 ! data $end", "#0 b0 !")
    with path.open("a") as stream:
        for tick in range(1, 10001):
            stream.write(f"#{tick} b{tick % 2} !\n")
    signals, _, _ = read_vcd(path, toggle_coverage=True)
    tracker = signals["!"]["stats"]["coverage"]
    assert len(tracker.seen) == 4
    assert tracker.summary()["covered_bits"] == 1
    default, _, _ = read_vcd(path)
    assert "coverage" not in default["!"]["stats"]


def test_threshold_uses_bit_counts_instead_of_display_rounding(tmp_path):
    path = trace(tmp_path, "$var wire 3 ! data $end", "#0 b0 ! #1 b11 ! #2 b0 !")
    # Two thirds displays as 66.6667% but is strictly below that target.
    result = run(path, "--toggle-coverage", "--min-toggle-coverage", "66.6667")
    assert result.returncode == 1
    assert "2/3 bits covered" in result.stdout


def test_no_flags_preserves_default_schema():
    plain = json.loads(run(EXAMPLE, "-f", "json").stdout)
    enabled = json.loads(run(EXAMPLE, "--toggle-coverage", "-f", "json").stdout)
    del enabled["toggle_coverage"]
    for row in enabled["signals"]:
        del row["toggle_coverage"]
    assert plain == enabled
    assert run(EXAMPLE, "-f", "csv").stdout.splitlines()[0] == "signal,width,toggles,glitch,status"
