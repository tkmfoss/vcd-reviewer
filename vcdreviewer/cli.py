"""The command-line interface: reads the options and runs the report."""

import argparse
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import read_vcd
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
    parser.add_argument("-v", "--version", action="version",
                        version=f"vcdreviewer {__version__}")
    return parser


def main():
    args = build_parser().parse_args()

    try:
        signals, timescale, end_time = read_vcd(
            args.load, glitch_limit=args.glitch
        )
    except OSError as error:
        sys.exit(f"vcdreviewer: cannot read file: {error}")

    print_report(args.load, signals, timescale, end_time,
                 clock_name=args.clock, glitch_limit=args.glitch)