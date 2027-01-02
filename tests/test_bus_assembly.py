"""Tests for issue #32: streaming reconstruction of logical VCD buses."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from vcdreviewer.parser import read_vcd
from vcdreviewer.report import build_report
from vcdreviewer.timing import TimingOptions


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "vcd-reviewer.py"


def make_trace(tmp_path, declarations, body):
    path = tmp_path / "bus.vcd"
    path.write_text(
        "$timescale 1ns $end\n"
        "$scope module tb $end\n"
        + declarations
        + "\n$upscope $end\n$enddefinitions $end\n"
        + body
        + "\n",
        encoding="utf-8",
    )
    return path


def run(path, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "-l", str(path), *args],
        capture_output=True,
        text=True,
    )


def assembled(signals, name):
    return next(signal for signal in signals.values() if signal["name"] == name)


def test_scalar_bit_selects_assemble_in_declared_index_order(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 1! 0"\n#5 0! 1"\n#10 1! 0"',
    )
    signals, _, end_time = read_vcd(path, assemble_buses=["tb.data[1:0]"])
    bus = assembled(signals, "tb.data[1:0]")

    assert end_time == 10
    assert bus["width"] == 2
    assert bus["stats"]["previous_value"] == "10"
    assert bus["stats"]["toggle_count"] == 2


@pytest.mark.parametrize(
    ("declarations", "body", "selection", "expected"),
    [
        (
            '$var wire 2 a data [4:3] $end\n$var wire 2 b data [2:1] $end',
            "#0 b10 a b01 b",
            "tb.data[4:1]",
            "1001",
        ),
        (
            '$var wire 2 a data [1:2] $end\n$var wire 2 b data [3:4] $end',
            "#0 b10 a b01 b",
            "tb.data[1:4]",
            "1001",
        ),
        (
            '$var wire 2 a data [7:6] $end\n$var wire 1 b data [5] $end\n'
            '$var wire 1 c data [4] $end',
            "#0 b10 a 1b 0c",
            "tb.data[7:4]",
            "1010",
        ),
    ],
)
def test_vector_slices_and_ascending_ranges(
    tmp_path, declarations, body, selection, expected
):
    path = make_trace(tmp_path, declarations, body)
    signals, _, _ = read_vcd(path, assemble_buses=[selection])
    assert assembled(signals, selection)["stats"]["previous_value"] == expected


def test_same_tick_updates_are_coalesced_independent_of_record_order(tmp_path):
    declarations = '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end'
    first = make_trace(tmp_path, declarations, '#0 1! 0"\n#10 0! 1"')
    reversed_order = make_trace(tmp_path, declarations, '#0 0" 1!\n#10 1" 0!')

    results = []
    for path in (first, reversed_order):
        signals, _, _ = read_vcd(path, assemble_buses=["tb.data[1:0]"])
        stats = assembled(signals, "tb.data[1:0]")["stats"]
        results.append((stats["previous_value"], stats["toggle_count"]))

    assert results == [("01", 1), ("01", 1)]


def test_x_and_z_are_preserved_until_each_bit_is_observed(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 1"\n#5 z!\n#10 x"',
    )
    signals, _, _ = read_vcd(path, assemble_buses=["tb.data[1:0]"])
    bus = assembled(signals, "tb.data[1:0]")

    assert bus["stats"]["previous_value"] == "zx"
    assert bus["stats"]["all_unknown"] is False


@pytest.mark.parametrize(
    ("declarations", "message", "selection"),
    [
        (
            '$var wire 1 ! data [1] $end',
            "missing source coverage",
            "tb.data[1:0]",
        ),
        (
            '$var wire 2 a data [2:1] $end\n$var wire 2 b data [1:0] $end',
            "overlapping source declarations",
            "tb.data[2:0]",
        ),
        (
            '$var wire 1 ! data [1:0] $end',
            "has width 1",
            "tb.data[2:0]",
        ),
        (
            '$var real 1 ! data [1] $end',
            "missing source coverage",
            "tb.data[1:0]",
        ),
    ],
)
def test_invalid_source_coverage_is_rejected(
    tmp_path, declarations, message, selection
):
    path = make_trace(tmp_path, declarations, "#0")
    with pytest.raises(ValueError, match=message):
        read_vcd(path, assemble_buses=[selection])


def test_existing_signal_name_collision_is_rejected(tmp_path):
    path = make_trace(tmp_path, '$var wire 2 ! data[1:0] $end', "#0 b00 !")
    with pytest.raises(ValueError, match="collides with an existing signal"):
        read_vcd(path, assemble_buses=["tb.data[1:0]"])


def test_explicit_var_range_name_collision_is_rejected(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 4 ! data [3:0] $end',
        '#0 b0000 !',
    )
    with pytest.raises(ValueError, match="collides with an existing signal"):
        read_vcd(path, assemble_buses=["tb.data[3:0]"])


def test_time_window_uses_pre_window_bus_state_and_inclusive_bounds(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 0! 0"\n#5 1!\n#10 1"\n#20 0!\n#21 1"',
    )
    timing = TimingOptions(start=10, end=20)
    signals, scale, end_time = read_vcd(
        path, timing=timing, assemble_buses=["tb.data[1:0]"]
    )
    report = build_report(path, signals, scale, end_time, timing=timing)
    bus = next(row for row in report["signals"] if row["name"] == "tb.data[1:0]")

    assert bus["toggles"] == 2
    assert bus["width"] == 2
    assert report["metadata"]["window_start"] == 10
    assert report["metadata"]["window_end"] == 20



def test_pre_window_bus_carry_in_does_not_hide_xz_at_window_start(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 0! 0"\n#10 x! z"',
    )
    signals, _, _ = read_vcd(
        path,
        timing=TimingOptions(start=10),
        assemble_buses=["tb.data[1:0]"],
    )
    stats = assembled(signals, "tb.data[1:0]")["stats"]

    # The pre-window value is carried in, but it must not provide a
    # previous_time that suppresses the X/Z-at-window-start warning.
    assert stats["previous_value"] == "xz"
    assert stats["previous_time"] == 10
    assert stats["all_unknown"] is True

def test_virtual_bus_participates_in_toggle_coverage(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 1! 0"\n#5 0! 1"\n#10 1! 0"',
    )
    result = run(
        path, "--assemble-bus", "tb.data[1:0]",
        "--toggle-coverage", "--format", "json",
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    bus = next(row for row in report["signals"] if row["name"] == "tb.data[1:0]")

    assert bus["toggle_coverage"]["covered_bits"] == 2
    assert bus["toggle_coverage"]["total_bits"] == 2
    assert bus["toggles"] == 2


def test_virtual_bus_is_in_text_json_and_csv_exports(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 0! 0"\n#1 1! 1"',
    )
    text_result = run(path, "--assemble-bus", "tb.data[1:0]")
    json_result = run(path, "--assemble-bus", "tb.data[1:0]", "--format", "json")
    csv_result = run(path, "--assemble-bus", "tb.data[1:0]", "--format", "csv")

    assert text_result.returncode == 0, text_result.stderr
    assert "tb.data[1:0]" in text_result.stdout
    assert json_result.returncode == 0, json_result.stderr
    assert any(row["name"] == "tb.data[1:0]"
               for row in json.loads(json_result.stdout)["signals"])
    assert csv_result.returncode == 0, csv_result.stderr
    assert any(row["signal"] == "tb.data[1:0]"
               for row in csv.DictReader(io.StringIO(csv_result.stdout)))


def test_default_output_does_not_include_virtual_buses(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 0! 0"',
    )
    default = json.loads(run(path, "--format", "json").stdout)
    enabled = json.loads(
        run(path, "--assemble-bus", "tb.data[1:0]", "--format", "json").stdout
    )

    assert len(default["signals"]) == 2
    assert len(enabled["signals"]) == 3
    assert all(row["name"] != "tb.data[1:0]" for row in default["signals"])


def test_large_synthetic_trace_keeps_only_bounded_signal_state(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#0 0! 0"',
    )
    with path.open("a", encoding="utf-8") as stream:
        for tick in range(1, 20001):
            bit = str(tick % 2)
            stream.write(f'#{tick} {bit}! {bit}"\n')

    signals, _, end_time = read_vcd(path, assemble_buses=["tb.data[1:0]"])
    bus = assembled(signals, "tb.data[1:0]")
    stats = bus["stats"]

    assert end_time == 20000
    assert stats["toggle_count"] == 20000
    assert "changes" not in bus
    assert "history" not in stats
    assert len(stats["previous_value"]) == 2


def test_multiple_buses_can_be_selected_and_invalid_cli_options_fail_cleanly(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! a [1] $end\n'
        '$var wire 1 " a [0] $end\n'
        '$var wire 1 # b [1] $end\n'
        '$var wire 1 % b [0] $end',
        '#0 0! 1" 1# 0%',
    )
    result = run(
        path, "--assemble-bus", "tb.a[1:0]",
        "--assemble-bus", "tb.b[1:0]", "--format", "json",
    )
    assert result.returncode == 0, result.stderr
    names = {row["name"] for row in json.loads(result.stdout)["signals"]}
    assert {"tb.a[1:0]", "tb.b[1:0]"} <= names

    invalid = run(path, "--assemble-bus", "tb.a")
    assert invalid.returncode == 2
    assert "invalid bus" in invalid.stderr


def test_huge_malformed_source_range_is_rejected_without_expansion(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1000000000000000000000000000000:0] $end',
        "#0",
    )
    with pytest.raises(ValueError, match="but has width 1"):
        read_vcd(path, assemble_buses=["tb.data[1:0]"])


def test_huge_requested_bus_range_is_rejected_before_allocation(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [0] $end',
        "#0",
    )
    with pytest.raises(ValueError, match="width must be between"):
        read_vcd(path, assemble_buses=["tb.data[1000000000000:0]"])


def test_first_bus_observation_after_window_end_is_ignored(tmp_path):
    path = make_trace(
        tmp_path,
        '$var wire 1 ! data [1] $end\n$var wire 1 " data [0] $end',
        '#20 1! 1"',
    )
    signals, _, _ = read_vcd(
        path,
        timing=TimingOptions(start=0, end=10),
        assemble_buses=["tb.data[1:0]"],
    )
    stats = assembled(signals, "tb.data[1:0]")["stats"]

    assert stats["previous_value"] is None
    assert stats["toggle_count"] == 0
