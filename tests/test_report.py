"""Tests for structured JSON/CSV report export and CLI output flags."""

import csv
import io
import json
import sys

import pytest

from vcdreviewer.cli import build_parser, main
from vcdreviewer.report import format_report


def _sample_signals():
    return {
        "clk": {
            "name": "top.clk",
            "width": 1,
            "stats": {
                "toggle_count": 10,
                "rising_edge_count": 5,
                "first_rising_edge": 0,
                "last_rising_edge": 40,
                "has_changes": True,
                "all_unknown": False,
                "glitch_count": 0,
            },
        },
        "data": {
            "name": "top.data",
            "width": 1,
            "stats": {
                "toggle_count": 4,
                "rising_edge_count": 2,
                "first_rising_edge": 5,
                "last_rising_edge": 25,
                "has_changes": True,
                "all_unknown": False,
                "glitch_count": 1,
            },
        },
    }


def _sample_cycle_signals():
    signals = _sample_signals()
    stats = signals["clk"]["stats"]

    stats.update({
        "short_cycle_count": 1,
        "normal_cycle_count": 2,
        "long_cycle_count": 1,
        "min_cycle_period": 8,
        "max_cycle_period": 12,
        "first_short_cycle": (0, 8, 8),
        "first_long_cycle": (28, 40, 12),
    })

    return signals

def test_parser_default_and_custom_format_output_flags():
    parser = build_parser()

    defaults = parser.parse_args(["--load", "sample.vcd"])
    assert defaults.format == "text"
    assert defaults.output is None

    short_flags = parser.parse_args(
        ["-l", "sample.vcd", "-f", "csv", "-o", "out.csv"]
    )
    assert short_flags.format == "csv"
    assert short_flags.output == "out.csv"

    long_flags = parser.parse_args(
        ["--load", "sample.vcd", "--format", "json", "--output", "out.json"]
    )
    assert long_flags.format == "json"
    assert long_flags.output == "out.json"


def test_text_report_preserves_summary_and_warnings():
    rendered = format_report(
        "sample.vcd", _sample_signals(), 1e-9, 50, glitch_limit=2, fmt="text"
    )
    assert "File: sample.vcd" in rendered
    assert "top.clk" in rendered
    assert "top.data" in rendered
    assert "WARNING: 1 glitch(es)" in rendered
    assert "Summary: 2 signals, 14 value changes, 1 warning(s)" in rendered


def test_text_report_includes_cycle_detection():
    rendered = format_report(
        "sample.vcd",
        _sample_cycle_signals(),
        1e-9,
        50,
        period=10,
        tolerance=1,
        fmt="text",
    )

    assert "Cycles: 4 complete, 1 short, 2 normal, 1 long" in rendered
    assert "Min period: 8 time units, Max period: 12 time units" in rendered
    assert "First short cycle: 0-8 (8 time units)" in rendered
    assert "First long cycle: 28-40 (12 time units)" in rendered

def test_json_report_includes_cycle_detection():
    rendered = format_report(
        "sample.vcd",
        _sample_cycle_signals(),
        1e-9,
        50,
        period=10,
        tolerance=1,
        fmt="json",
    )

    payload = json.loads(rendered)
    clock = payload["signals"][0]["clock"]

    assert clock["expected_period"] == 10
    assert clock["tolerance"] == 1
    assert clock["complete_cycles"] == 4
    assert clock["short_cycles"] == 1
    assert clock["normal_cycles"] == 2
    assert clock["long_cycles"] == 1
    assert clock["min_cycle_period"] == 8
    assert clock["max_cycle_period"] == 12
    assert clock["first_short_cycle"] == [0, 8, 8]
    assert clock["first_long_cycle"] == [28, 40, 12]

def test_csv_report_includes_cycle_detection():
    rendered = format_report(
        "sample.vcd",
        _sample_cycle_signals(),
        1e-9,
        50,
        period=10,
        tolerance=1,
        fmt="csv",
    )

    rows = list(csv.DictReader(io.StringIO(rendered)))
    clk_row = next(r for r in rows if r["signal"] == "top.clk")

    assert clk_row["complete_cycles"] == "4"
    assert clk_row["short_cycles"] == "1"
    assert clk_row["normal_cycles"] == "2"
    assert clk_row["long_cycles"] == "1"
    assert clk_row["min_cycle_period"] == "8"
    assert clk_row["max_cycle_period"] == "12"
    assert clk_row["first_short_cycle"] == "(0, 8, 8)"
    assert clk_row["first_long_cycle"] == "(28, 40, 12)"

def test_json_report_structure_and_roundtrip():
    rendered = format_report(
        "sample.vcd", _sample_signals(), 1e-9, 50, glitch_limit=2, fmt="json"
    )
    payload = json.loads(rendered)

    assert set(payload.keys()) == {"metadata", "signals", "glitches"}
    assert payload["metadata"]["file"] == "sample.vcd"
    assert payload["metadata"]["signal_count"] == 2
    assert payload["metadata"]["total_changes"] == 14
    assert payload["metadata"]["warning_count"] == 1
    assert payload["metadata"]["clock_signal"] == "top.clk"

    assert len(payload["signals"]) == 2
    assert len(payload["glitches"]) == 1
    assert payload["glitches"][0] == {
        "signal": "top.data",
        "count": 1,
        "limit": 2,
    }


def test_csv_report_columns_and_signal_rows():
    rendered = format_report(
        "sample.vcd", _sample_signals(), 1e-9, 50, glitch_limit=2, fmt="csv"
    )
    rows = list(csv.DictReader(io.StringIO(rendered)))

    assert len(rows) == 2
    assert set(rows[0].keys()) == {"signal", "width", "toggles", "glitch", "status"}

    clk_row = next(r for r in rows if r["signal"] == "top.clk")
    assert clk_row["width"] == "1"
    assert clk_row["toggles"] == "10"
    assert clk_row["glitch"] == "0"
    assert clk_row["status"] == "clock"

    data_row = next(r for r in rows if r["signal"] == "top.data")
    assert data_row["toggles"] == "4"
    assert data_row["glitch"] == "1"
    assert data_row["status"] == "1 glitch(es)"


def test_format_report_rejects_unknown_format():
    with pytest.raises(ValueError, match="Unsupported format"):
        format_report("sample.vcd", _sample_signals(), 1e-9, 50, fmt="xml")


def test_cli_writes_output_file_and_handles_oserror(tmp_path, monkeypatch, capsys):
    vcd_file = tmp_path / "sample.vcd"
    vcd_file.write_text(
        "$timescale 1ns $end\n"
        "$var wire 1 ! clk $end\n"
        "$enddefinitions $end\n"
        "#0\n0!\n#10\n1!\n#20\n0!\n",
        encoding="utf-8",
    )

    # 1. JSON output written to file without polluting stdout
    json_out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["vcdreviewer", "-l", str(vcd_file), "-f", "json", "-o", str(json_out)],
    )
    main()
    assert capsys.readouterr().out == ""
    assert json_out.exists()
    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed["metadata"]["signal_count"] == 1

    # 2. CSV output written to stdout when --output is omitted
    monkeypatch.setattr(
        sys,
        "argv",
        ["vcdreviewer", "-l", str(vcd_file), "--format", "csv"],
    )
    main()
    stdout_csv = capsys.readouterr().out
    csv_rows = list(csv.DictReader(io.StringIO(stdout_csv)))
    assert len(csv_rows) == 1
    assert csv_rows[0]["signal"] == "clk"

    # 3. Unwritable output path exits cleanly via SystemExit
    bad_out = tmp_path / "nonexistent_dir" / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["vcdreviewer", "-l", str(vcd_file), "-f", "json", "-o", str(bad_out)],
    )
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert "cannot write file" in str(exc_info.value)
