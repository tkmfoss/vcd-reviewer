"""The command-line interface: reads the options and runs the report."""

import argparse
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import VCDParseError, parse_vcd
from vcdreviewer.report import print_report


def build_parser():
    parser = argparse.ArgumentParser(
        prog="vcdreviewer",
        description="A command-line analyzer for VCD waveform files.")
    parser.add_argument("-l", "--load", required=True, metavar="FILE",
                        help="VCD file to analyze")
    parser.add_argument("-c", "--clock", metavar="NAME",
                        help="clock signal name (default: clk or clock)")
    parser.add_argument("-g", "--glitch", type=int, default=0, metavar="N",
                        help="flag pulses shorter than N time units")
    parser.add_argument("--strict", action="store_true",
                        help="reject malformed VCD records instead of recovering")
    parser.add_argument("-v", "--version", action="version",
                        version=f"vcdreviewer {__version__}")
    return parser


def main():
    args = build_parser().parse_args()

    try:
        result = parse_vcd(args.load, strict=args.strict)
    except OSError as error:
        sys.exit(f"vcdreviewer: cannot read file: {error}")
    except VCDParseError as error:
        details = "\n".join(f"  - {diag.format()}" for diag in error.diagnostics)
        sys.exit(f"vcdreviewer: invalid VCD file:\n{details}")

    print_report(
        args.load,
        result.signals,
        result.timescale,
        result.end_time,
        clock_name=args.clock,
        glitch_limit=args.glitch,
        diagnostics=result.errors,
    )
