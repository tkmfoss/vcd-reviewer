"""Issue #14 regression, integration and deterministic fuzz tests."""
import random
import subprocess
import sys
from pathlib import Path

import pytest

from vcdreviewer.parser import Diagnostic, VCDParseError, read_vcd

ROOT = Path(__file__).resolve().parent.parent
HEADER = """$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var wire 4 # data [3:0] $end
$var real 1 % temperature $end
$upscope $end
$enddefinitions $end
"""


def write(tmp_path, text):
    path = tmp_path / "input.vcd"
    path.write_text(text, encoding="utf-8")
    return path


def recover(path):
    diagnostics = []
    result = read_vcd(path, mode="tolerant", on_diagnostic=diagnostics.append)
    return result, diagnostics


def cli(path, *args):
    return subprocess.run([sys.executable, str(ROOT / "vcd-reviewer.py"),
                           "-l", str(path), *args], capture_output=True, text=True)


@pytest.mark.parametrize("record,category", [
    ("#oops", "invalid_timestamp"), ("#-1", "invalid_timestamp"),
    ("#18446744073709551616", "invalid_timestamp"),
    ("#" + "9" * 5000, "invalid_timestamp"),
    ("1?", "unknown_identifier"), ("1", "unknown_identifier"),
    ("b102 #", "invalid_value"), ("b #", "invalid_value"),
    ("b11111 #", "invalid_value"), ("rgarbage %", "invalid_value"),
    ("r1.0 !", "invalid_value"), ("b1 %", "invalid_value"),
    ("b1010", "missing_identifier"), ("garbage", "unexpected_token"),
    ("$dumpvars", "unterminated_dump"),
])
def test_strict_diagnostics(tmp_path, record, category):
    path = write(tmp_path, HEADER + "#0\n" + record)
    with pytest.raises(VCDParseError) as exc:
        read_vcd(path)
    diagnostic = exc.value.diagnostic
    assert isinstance(diagnostic, Diagnostic)
    assert diagnostic.line == 9
    assert diagnostic.category == category


@pytest.mark.parametrize("bad", ["#-1", "#oops", "#2"])
def test_timestamp_quarantine(tmp_path, bad):
    path = write(tmp_path, HEADER + f"#5\n0!\n{bad}\n1!\n#10\n1!\n")
    (signals, _, end), diagnostics = recover(path)
    stats = signals["!"]["stats"]
    assert end == 10
    assert stats["toggle_count"] == 2
    assert stats["first_rising_edge"] == 10
    assert diagnostics[0].category == "invalid_timestamp"


@pytest.mark.parametrize("bad", ["b1010", "r2.5", "b102", "b", "r"])
def test_missing_vector_identifier_preserves_timestamp(tmp_path, bad):
    path = write(tmp_path, HEADER + "#0\n0!\n" + bad + "\n#10\n1!\n")
    (signals, _, end), diagnostics = recover(path)
    assert end == 10
    assert signals["!"]["stats"]["first_rising_edge"] == 10
    assert diagnostics[0].category == "missing_identifier"


def test_missing_vector_identifier_preserves_scalar(tmp_path):
    path = write(tmp_path, HEADER + "#0\n0!\nb10\n1!\n")
    (signals, _, _), diagnostics = recover(path)
    assert signals["!"]["stats"]["toggle_count"] == 2
    assert diagnostics[0].category == "missing_identifier"


def test_invalid_declarations_do_not_mutate_signals(tmp_path):
    header = HEADER.replace("$upscope", "$var wire 0 a bad $end\n"
                            "$var wire -2 b bad2 $end\n"
                            "$var wire 1000001 c bad3 $end\n"
                            "$var wire 2 d bad4 nonsense $end\n"
                            "$var wire 1 e bad5\n"
                            "$var wire 1 f good $end\n$upscope")
    (signals, _, _), diagnostics = recover(write(tmp_path, header + "#0\n1f\n"))
    assert set(signals) == {"!", "#", "%", "f"}
    assert signals["f"]["stats"]["previous_value"] == "1"
    assert [d.category for d in diagnostics] == ["invalid_width"] * 3 + ["invalid_range", "missing_end"]


@pytest.mark.parametrize("header,category", [
    ("", "missing_header_end"),
    ("$comment incomplete", "truncated_metadata"),
    ("$scope module tb", "missing_end"),
    ("$scope invalid tb $end", "invalid_scope"),
    ("$scope module tb $end\n$enddefinitions $end", "unbalanced_scope"),
    ("$enddefinitions", "missing_end"),
    ("$timescale 0ns $end", "invalid_timescale"),
    ("$timescale 1 ns", "missing_end"),
    ("$timescale 1ns $end\n$timescale 10ps $end", "duplicate_timescale"),
    ("$var wire 1 ! a $end\n$var wire 2 ! b $end", "conflicting_identifier"),
])
@pytest.mark.parametrize("mode", ["strict", "tolerant"])
def test_unrecoverable_structure(tmp_path, header, category, mode):
    with pytest.raises(VCDParseError) as exc:
        read_vcd(write(tmp_path, header), mode=mode)
    assert exc.value.diagnostic.category == category
    assert exc.value.diagnostic.fatal


def test_declared_punctuation_and_keyword_identifiers(tmp_path):
    text = "$timescale 10 ps $end $scope module tb $end "
    text += "$var wire 4 #10 data $end $var wire 4 $end bus $end "
    text += "$var wire 4 $var other $end $upscope $end $enddefinitions $end\n"
    text += "#0 b10 #10 b11 $end b100 $var #10 b1010 #10"
    signals, scale, end = read_vcd(write(tmp_path, text))
    assert scale == 10e-12 and end == 10
    assert signals["#10"]["stats"]["previous_value"] == "1010"
    assert signals["$end"]["stats"]["previous_value"] == "0011"
    assert signals["$var"]["stats"]["previous_value"] == "0100"


def test_valid_metadata_real_and_vectors(tmp_path):
    path = write(tmp_path, HEADER + "$comment #400 $var fake $end\n#0\n"
                 "$dumpvars\n0! bX # r-1.2e+3 %\n$end\n#5\n1! b0001 # R.5 %\n")
    signals, _, end = read_vcd(path)
    assert end == 5
    assert signals["#"]["stats"]["previous_value"] == "0001"
    assert signals["%"]["stats"]["previous_value"] == ".5"
    assert signals["!"]["stats"]["rising_edge_count"] == 1


def test_encoding_error(tmp_path):
    path = tmp_path / "binary.vcd"
    path.write_bytes(HEADER.encode() + b"#0\n\xff\n")
    with pytest.raises(VCDParseError) as exc:
        read_vcd(path)
    assert exc.value.diagnostic.line == 9
    assert exc.value.diagnostic.category == "encoding"


def test_cli_modes(tmp_path):
    path = write(tmp_path, HEADER + "#0\n0!\n#bad\n1!\n#10\n1!\n")
    strict = cli(path, "--strict")
    assert strict.returncode == 1 and "Summary:" not in strict.stdout
    assert "line 10 [invalid_timestamp]" in strict.stderr
    partial = cli(path, "--tolerant")
    assert partial.returncode == 2 and "PARTIAL REPORT" in partial.stdout
    assert "Summary:" in partial.stdout and "Traceback" not in partial.stderr
    fatal = cli(write(tmp_path, "$enddefinitions"), "--tolerant")
    assert fatal.returncode == 1 and "Summary:" not in fatal.stdout
    assert "Traceback" not in fatal.stderr
    assert cli(path, "--strict", "--tolerant").returncode == 2


def test_seeded_fuzz(tmp_path):
    rng = random.Random(14)
    alphabet = "01xzbr#$end!? %\n\t-9"
    for _ in range(350):
        mutated = "".join(rng.choices(alphabet, k=rng.randrange(120)))
        path = write(tmp_path, rng.choice([HEADER, ""]) + mutated)
        for mode in ("strict", "tolerant"):
            try:
                signals, _, end = read_vcd(path, mode=mode, on_diagnostic=lambda d: None)
            except VCDParseError:
                continue
            assert end >= 0
            assert all(s["width"] > 0 for s in signals.values())
            for signal in signals.values():
                stats = signal["stats"]
                assert stats["previous_time"] is None or 0 <= stats["previous_time"] <= end


def test_truncated_declaration_preserves_next_directive(tmp_path):
    header = HEADER.replace("$upscope", "$var wire 1\n$var wire 1 a good $end\n$upscope")
    (signals, _, _), diagnostics = recover(write(tmp_path, header + "#0\n1a\n"))
    assert signals["a"]["stats"]["previous_value"] == "1"
    assert [d.category for d in diagnostics] == ["missing_end"]


def test_unbalanced_close_recovery(tmp_path):
    header = HEADER.replace("$enddefinitions", "$upscope $end\n$enddefinitions")
    (signals, _, _), diagnostics = recover(write(tmp_path, header + "#0\n1!\n"))
    assert signals["!"]["name"] == "tb.clk"
    assert diagnostics[0].category == "unbalanced_scope"


def test_dump_recovery(tmp_path):
    path = write(tmp_path, HEADER + "#0\n$dumpvars\n0!\n#10\n1!\n")
    (signals, _, end), diagnostics = recover(path)
    assert end == 10 and signals["!"]["stats"]["previous_value"] == "1"
    assert diagnostics[0].category == "unterminated_dump"
