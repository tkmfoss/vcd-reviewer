
from vcdreviewer.parser import read_vcd


def test_real_valued_signal_changes_are_recorded(tmp_path):
    vcd_content = """$timescale 1ns $end
$scope module tb $end
$var real 1 ! temperature $end
$upscope $end
$enddefinitions $end
#0
r25.0 !
#10
R26.5 !
"""

    vcd_file = tmp_path / "real_signal.vcd"
    vcd_file.write_text(vcd_content)

    signals, timescale, end_time = read_vcd(vcd_file)

    assert signals["!"]["name"] == "tb.temperature"
    assert signals["!"]["changes"] == [
        (0, "25.0"),
        (10, "26.5"),
    ]
    assert end_time == 10
