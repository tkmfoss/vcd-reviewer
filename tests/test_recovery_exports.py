"""Ensure parser recovery does not break report export."""
import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HEADER = "$timescale 1ns $end\n$var wire 1 ! clk $end\n$enddefinitions $end\n"


def run(path, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "vcd-reviewer.py"), "-l", str(path), *args],
        capture_output=True, text=True,
    )


@pytest.mark.parametrize("fmt", ["json", "csv"])
def test_valid_structured_exports(tmp_path, fmt):
    path = tmp_path / "valid.vcd"
    path.write_text(HEADER + "#0\n0!\n#5\n1!\n")
    result = run(path, "--tolerant", "--format", fmt)
    assert result.returncode == 0
    assert result.stderr == ""
    if fmt == "json":
        assert json.loads(result.stdout)["metadata"]["signal_count"] == 1
    else:
        assert list(csv.DictReader(io.StringIO(result.stdout)))[0]["signal"] == "clk"


@pytest.mark.parametrize("fmt", ["json", "csv"])
@pytest.mark.parametrize("to_file", [False, True])
def test_partial_structured_export_is_suppressed(tmp_path, fmt, to_file):
    path = tmp_path / "bad.vcd"
    path.write_text(HEADER + "#0\n0!\n#bad\n#5\n1!\n")
    output = tmp_path / "report"
    args = ["--tolerant", "--format", fmt]
    if to_file:
        args += ["--output", str(output)]
    result = run(path, *args)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "export suppressed" in result.stderr
    assert "invalid_timestamp" in result.stderr
    assert not output.exists()


def test_partial_text_file_is_labelled(tmp_path):
    path = tmp_path / "bad.vcd"
    path.write_text(HEADER + "#0\n0!\n#bad\n#5\n1!\n")
    output = tmp_path / "report.txt"
    result = run(path, "--tolerant", "--output", str(output))
    assert result.returncode == 2
    assert result.stdout == ""
    assert output.read_text().startswith("PARTIAL REPORT:")
    assert "Summary:" in output.read_text()
