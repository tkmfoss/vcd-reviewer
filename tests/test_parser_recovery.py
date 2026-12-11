import random
from pathlib import Path

import pytest

from vcdreviewer.parser import (
    VCDParseError,
    get_timescale,
    parse_vcd,
    parse_vcd_text,
    read_vcd,
)

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample.vcd"


def test_get_timescale_validation():
    assert get_timescale("10 ps") == pytest.approx(10e-12)
    with pytest.raises(ValueError):
        get_timescale("")
    with pytest.raises(ValueError):
        get_timescale("0ns")
    with pytest.raises(ValueError):
        get_timescale("ns")
    with pytest.raises(ValueError):
        get_timescale("1xs")


def test_empty_input_fails_in_strict_and_recovers_in_tolerant():
    tolerant = parse_vcd_text("   \n\n  ", strict=False)
    assert tolerant.signals == {}
    assert tolerant.end_time == 0
    assert any(d.category == "eof" for d in tolerant.errors)

    with pytest.raises(VCDParseError) as exc_info:
        parse_vcd_text("", strict=True)
    assert exc_info.value.diagnostics[0].category == "eof"


def test_sample_vcd_passes_both_tolerant_and_strict_modes():
    tolerant = parse_vcd(SAMPLE, strict=False)
    strict = parse_vcd(SAMPLE, strict=True)
    assert tolerant.errors == []
    assert strict.errors == []
    assert set(strict.signals) == {"!", '"', "#"}
    assert strict.end_time == 50


def test_header_errors_recover_without_corrupting_valid_declarations():
    vcd = """$comment
  unterminated comment before timescale
$timescale badunit $end
$upscope $end
$scope module tb $end
$var wire badwidth ! bad_sig $end
$var wire 0 @ zero_sig $end
$var wire 1 # clk $end
$var reg 4 $ data [3:0] $end
$enddefinitions $end
#0
0#
b101 $
#10
1#
"""
    result = parse_vcd_text(vcd, strict=False)
    categories = [d.category for d in result.errors]
    assert "eof" in categories
    assert "timescale" in categories
    assert "scope" in categories
    assert "declaration" in categories

    # Valid timescale fallback (1e-9) and valid signals were preserved
    assert result.timescale == pytest.approx(1e-9)
    assert set(result.signals) == {"#", "$"}
    assert result.signals["#"]["changes"] == [(0, "0"), (10, "1")]
    assert result.signals["$"]["changes"] == [(0, "101")]

    with pytest.raises(VCDParseError) as exc_info:
        parse_vcd_text(vcd, strict=True)
    assert any(d.line == 3 and d.category == "timescale" for d in exc_info.value.diagnostics)


def test_body_recovery_for_timestamps_malformed_records_and_boundary_resync():
    vcd = """$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var reg 4 " bus $end
$var real 1 # temp $end
$upscope $end
$enddefinitions $end
#0
0!
b1010 "
#badtime
b1020 "
rnotanumber #
b1111
#15
1!
b0011 "
#5
0!
#20
r27.5 #
garbage_token
0
1!
"""
    result = parse_vcd_text(vcd, strict=False)

    # Non-monotonic #5 keeps #15 intact until #20; malformed b1111 before #15 did not eat #15
    assert result.end_time == 20
    assert result.signals["!"]["changes"] == [(0, "0"), (15, "1"), (15, "0"), (20, "1")]
    assert result.signals['"']["changes"] == [(0, "1010"), (15, "0011")]
    assert result.signals["#"]["changes"] == [(20, "27.5")]

    diag_lines = {(d.line, d.category) for d in result.errors}
    assert (11, "timestamp") in diag_lines
    assert (12, "value_change") in diag_lines
    assert (13, "value_change") in diag_lines
    assert (14, "value_change") in diag_lines
    assert (18, "timestamp") in diag_lines
    assert (22, "value_change") in diag_lines
    assert (23, "value_change") in diag_lines


def test_truncated_dump_and_missing_enddefinitions_handled_gracefully(tmp_path):
    vcd = """$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$enddefinitions $end
#0
$dumpvars
1!
#10
0!
b101"""
    vcd_file = tmp_path / "truncated.vcd"
    vcd_file.write_text(vcd)

    signals, timescale, end_time = read_vcd(vcd_file)
    assert timescale == pytest.approx(1e-9)
    assert end_time == 10
    assert signals["!"]["changes"] == [(0, "1"), (10, "0")]

    result = parse_vcd(vcd_file, strict=False)
    assert [d.category for d in result.errors] == ["eof", "eof"]

    no_enddefs = "$timescale 1ns $end\n$var wire 1 ! clk $end\n#5\n1!\n"
    resynced = parse_vcd_text(no_enddefs, strict=False)
    assert any(d.category == "header" for d in resynced.errors)
    assert resynced.signals["!"]["changes"] == [(5, "1")]


def test_fuzz_unexpected_and_corrupted_vcd_inputs_never_crash():
    rng = random.Random(20261212)
    fragments = [
        "$timescale", "1ns", "0fs", "bad", "$end", "$scope", "module", "tb", "$upscope",
        "$var", "wire", "1", "4", "!", '"', "clk", "$enddefinitions", "$dumpvars",
        "$comment", "#0", "#10", "#-5", "#abc", "0!", "1!", "0", "x", "b1010", "b",
        "b12x", "r3.14", "rNaN", "r", "unknown", "\x00\xff", "\n", " ", "\t",
    ]

    for _ in range(150):
        length = rng.randint(0, 60)
        sample = "".join(
            rng.choice(fragments) + rng.choice([" ", "\n", "  ", ""])
            for _ in range(length)
        )
        tolerant = parse_vcd_text(sample, strict=False)
        assert isinstance(tolerant.signals, dict)
        assert isinstance(tolerant.end_time, int)
        assert tolerant.end_time >= 0

        try:
            strict = parse_vcd_text(sample, strict=True)
            assert strict.errors == []
        except VCDParseError as err:
            assert len(err.diagnostics) >= 1
