"""The command-line interface: reads the options and runs the report."""

import argparse
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import VCDParseError, read_vcd
from vcdreviewer.report import format_report, print_report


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
    parser.add_argument("-f", "--format", choices=["text", "json", "csv"],
                        default="text",
                        help="report output format (default: text)")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="write report to FILE instead of stdout")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--strict", dest="mode", action="store_const",
                       const="strict", help="reject invalid VCD (default)")
    modes.add_argument("--tolerant", dest="mode", action="store_const",
                       const="tolerant", help="recover safe records; mark partial results")
    parser.set_defaults(mode="strict")
    parser.add_argument("-v", "--version", action="version",
                        version=f"vcdreviewer {__version__}")
    return parser


def main():
    args = build_parser().parse_args()
    errors = 0

    def diagnostic(item):
        nonlocal errors
        errors += 1
        print(f"{args.load}: {item}", file=sys.stderr)

    try:
        signals, timescale, end_time = read_vcd(
            args.load, glitch_limit=args.glitch, mode=args.mode,
            on_diagnostic=diagnostic,
        )
    except OSError as error:
        sys.exit(f"vcdreviewer: cannot read file: {error}")
    except VCDParseError as error:
        sys.exit(f"vcdreviewer: {args.load}: {error}")

    if errors and args.format != "text":
        print("Partial report: JSON/CSV export suppressed; use --format text.",
              file=sys.stderr)
        sys.exit(2)

    if args.format == "text" and not args.output and not errors:
        print_report(args.load, signals, timescale, end_time,
                     clock_name=args.clock, glitch_limit=args.glitch)
        return

    rendered = format_report(
        args.load,
        signals,
        timescale,
        end_time,
        clock_name=args.clock,
        glitch_limit=args.glitch,
        fmt=args.format,
    )

    if errors:
        rendered = (f"PARTIAL REPORT: {errors} parsing error(s); "
                    f"metrics may be incomplete.\n{rendered}")

    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8", newline="") as handle:
                handle.write(rendered)
                if not rendered.endswith("\n"):
                    handle.write("\n")
        except OSError as error:
            sys.exit(f"vcdreviewer: cannot write file: {error}")
    else:
        print(rendered)
    if errors:
        sys.exit(2)
