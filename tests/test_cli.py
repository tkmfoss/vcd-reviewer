
import subprocess
import sys
from pathlib import Path

from vcdreviewer.parser import read_vcd

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = str(ROOT / "vcd-reviewer.py")
SAMPLE = str(ROOT / "examples" / "sample.vcd")


def run(*args):
    """Run vcd-reviewer.py with the given options and return the result."""
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        capture_output=True,
        text=True,
    )


def test_version_option_prints_a_version():
    result = run("--version")
    assert result.returncode == 0
    assert "vcdreviewer" in result.stdout


def test_missing_file_gives_a_friendly_error():
    result = run("-l", "this-file-does-not-exist.vcd")
    assert result.returncode != 0
    assert "cannot read file" in result.stderr


def test_sample_file_produces_a_report():
    result = run("-l", SAMPLE)
    assert result.returncode == 0
    assert "Summary:" in result.stdout
    assert "tb.clk" in result.stdout


def test_long_signal_name_keeps_columns_aligned(tmp_path):
    long_name = "internal_clock_signal_with_a_very_long_name"

    vcd_content = f"""$timescale 1ns $end
$scope module tb $end
$scope module cpu $end
$scope module instruction_decoder $end
$var wire 1 ! {long_name} $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
0!
#5
1!
#10
0!
"""
    vcd_file = tmp_path / "long-name.vcd"
    vcd_file.write_text(vcd_content)

    result = run("-l", str(vcd_file))

    assert result.returncode == 0

    lines = result.stdout.splitlines()
    header = next(line for line in lines if "Width" in line)
    signal_line = next(line for line in lines if long_name in line)

    width_position = header.index("Width")
    assert signal_line[width_position:].lstrip().startswith("1")


def test_parser_handles_comments_timescale_and_bus_width(tmp_path):
    vcd_content = """$comment This is a test file $end
$date Today $end
$version Test Simulator $end
$timescale
    10
    ps
$end
$scope module tb $end
$var wire 4 # data [3:0] $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
b1 #
$end
#5
b1010 #
"""
    vcd_file = tmp_path / "streaming-test.vcd"
    vcd_file.write_text(vcd_content)

    signals, timescale, end_time = read_vcd(vcd_file)

    assert timescale == 10e-12
    assert end_time == 5
    assert signals["#"]["name"] == "tb.data"
    assert signals["#"]["width"] == 4

    stats = signals["#"]["stats"]

    assert stats["has_changes"] is True
    assert stats["toggle_count"] == 2
    assert stats["all_unknown"] is False
    assert stats["previous_value"] == "1010"
    assert stats["previous_time"] == 5


def test_large_vcd_does_not_store_signal_history(tmp_path):
    vcd_file = tmp_path / "large.vcd"

    with vcd_file.open("w") as f:
        f.write("""$comment Large test file $end
$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$upscope $end
$enddefinitions $end
""")

        for time in range(10000):
            f.write(f"#{time}\n")
            f.write("1!\n" if time % 2 else "0!\n")

    signals, timescale, end_time = read_vcd(vcd_file)

    stats = signals["!"]["stats"]

    assert end_time == 9999
    assert stats["toggle_count"] == 10000
    assert stats["has_changes"] is True
    assert "changes" not in signals["!"]
    assert len(stats) == 9


def test_streaming_metrics_are_calculated_correctly(tmp_path):
    vcd_content = """$timescale 1ns $end
$scope module tb $end
$var wire 1 ! clk $end
$var wire 1 " unknown_signal $end
$upscope $end
$enddefinitions $end
#0
0!
x"
#2
1!
#3
0!
#10
1!
"""

    vcd_file = tmp_path / "metrics.vcd"
    vcd_file.write_text(vcd_content)

    signals, timescale, end_time = read_vcd(
        vcd_file, glitch_limit=2
    )

    clock_stats = signals["!"]["stats"]
    unknown_stats = signals['"']["stats"]

    assert clock_stats["toggle_count"] == 4
    assert clock_stats["rising_edge_count"] == 2
    assert clock_stats["glitch_count"] == 1
    assert unknown_stats["all_unknown"] is True


def test_picosecond_timescale_reports_correct_clock_frequency(tmp_path):
    vcd_file = tmp_path / "ps-clock.vcd"
    vcd_file.write_text("""$timescale 1ps $end
$scope module tb $end
$var wire 1 ! clk $end
$upscope $end
$enddefinitions $end
#0
1!
#5
0!
#10
1!
#15
0!
#20
1!
""")

    result = run("-l", str(vcd_file))
    assert result.returncode == 0
    assert "100 GHz" in result.stdout


def test_spaced_picosecond_timescale_reports_correct_clock_frequency(tmp_path):
    vcd_file = tmp_path / "10ps-clock.vcd"
    vcd_file.write_text("""$timescale 10 ps $end
$scope module tb $end
$var wire 1 ! clk $end
$upscope $end
$enddefinitions $end
#0
1!
#5
0!
#10
1!
#15
0!
#20
1!
""")

    result = run("-l", str(vcd_file))
    assert result.returncode == 0
    assert "10 GHz" in result.stdout


def test_parser_detects_short_and_long_clock_cycles(tmp_path):
    from vcdreviewer.parser import read_vcd

    vcd_file = tmp_path / "clock_cycles.vcd"
    vcd_file.write_text(
        """$timescale 1ns $end
$scope module top $end
$var wire 1 ! clk $end
$upscope $end
$enddefinitions $end
#0
0!
#1
1!
#5
0!
#9
1!
#14
0!
#21
1!
#26
0!
#30
1!
""",
        encoding="utf-8",
    )

    signals, timescale, end_time = read_vcd(
        vcd_file,
        period=10,
        tolerance=1,
    )

    stats = signals["!"]["stats"]

    assert stats["short_cycle_count"] == 1
    assert stats["long_cycle_count"] == 1
    assert stats["normal_cycle_count"] == 1
    assert stats["min_cycle_period"] == 8
    assert stats["max_cycle_period"] == 12
    assert stats["first_short_cycle"] == (1, 9, 8)
    assert stats["first_long_cycle"] == (9, 21, 12)


def test_zero_period_is_rejected():
    result = run("-l", SAMPLE, "--period", "0")

    assert result.returncode != 0
    assert "--period must be greater than 0" in result.stderr


def test_negative_tolerance_is_rejected():
    result = run("-l", SAMPLE, "--period", "10", "--tolerance", "-1")

    assert result.returncode != 0
    assert "--tolerance cannot be negative" in result.stderr


def test_tolerance_requires_period():
    result = run("-l", SAMPLE, "--tolerance", "1")

    assert result.returncode != 0
    assert "--tolerance requires --period" in result.stderr
